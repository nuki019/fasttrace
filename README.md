# FastTrace

找出 Codex 和 Antigravity 把时间花在哪儿，让长命令早点把控制权交还给 Agent。

**FastTrace** 把工具调用、会话轮询和联网搜索整理成一份可在浏览器打开的耗时报告。**FastWait** 是随包提供的 [fastsh](https://github.com/QwinkleTee/fastsh) MCP 扩展，根据最近几次运行时长，决定这次等多久再转后台。

[下载 fasttrace.pyz](https://github.com/nuki019/fasttrace/releases/latest/download/fasttrace.pyz) · [发布记录](https://github.com/nuki019/fasttrace/releases) · [配置 FastWait](#配置-fastwait)

## 生成第一份报告

安装 Python 3.11 或更新版本，下载 `fasttrace.pyz`，在下载目录运行一条命令。

```console
python fasttrace.pyz report
```

打开生成的 `fasttrace-report.html`，即可查看最近 30 个完整自然日的数据。报告生成器只依赖 Python 标准库。使用源码时，在仓库根目录将 `python fasttrace.pyz` 换成 `python -m fasttrace`。

| 想知道什么 | 报告怎么看 |
| --- | --- |
| 一条很快的命令为什么等了几秒？ | 对比 Codex 记录的调用起止时间与工具计时。能唯一匹配审核事件时，单列审核耗时。 |
| Agent 反复取到了多少次空结果？ | 查看 fastsh 会话仍在运行且没有新增正文的读取次数。 |
| 哪些任务适合提前转后台？ | 按命令类型查看 FastWait 历史回放的命中率、过早返回次数和可并行工作的机会。 |
| 同一轮搜索能快多少？ | 对比实测耗时与两路、三路并发模拟的中位数和 P95。 |

### 指定时间和输出

```console
python fasttrace.pyz report --days 7 --now --out week.html --json week.json
python fasttrace.pyz report --days 31 --until 2026-02-01 --out january.html
```

第一条命令统计截至当前的七天，第二条统计一月整月。`--until` 指定本地时间的结束日期，统计到该日零点为止。重复生成同名报告时加 `--force`。

| 参数 | 默认数据目录 | 使用的文件 |
| --- | --- | --- |
| `--codex-dir` | `~/.codex` | `thread_history_1.sqlite`、`logs_2.sqlite` |
| `--ag-dir` | `~/.gemini/antigravity/conversations` | `*.db` |

## 配置 FastWait

适合测试、构建、数据处理等可以在后台继续运行的任务。比如连续四次跑同一类慢测试，前三次都超过 10 秒，FastWait 就会在第四次等待约 1 秒后返回会话编号。Agent 可以先做其他工作，再用编号取回结果。

### 1. 接入 fastsh

在 MCP 客户端的 fastsh 配置里修改启动命令和参数，保留原有服务名、环境变量和工作目录限制。下面的示例使用 Windows 路径。

```json
{
  "command": "C:/path/to/python.exe",
  "args": ["C:/path/to/fasttrace.pyz", "serve", "--root", "D:/project"]
}
```

将路径换成本机实际位置。FastWait 默认查找 `%LOCALAPPDATA%/fastsh/fastsh.exe`，也可以用 `--fastsh` 指定绝对路径。取回已有会话的结果后，重新连接 MCP 服务。

### 2. 启动任务

给 fastsh 的 `session` 工具传入 `fastwait: true`。

```json
{
  "action": "start",
  "cmd": "python -m unittest discover -s tests",
  "cwd": "D:/project",
  "fastwait": true
}
```

如果任务在等待期内结束，这次调用直接返回输出和退出状态。如果返回 `still running`，进程继续运行。用响应中的会话编号替换下面的 `s1`。

```json
{"action": "read", "id": "s1", "fastwait": true}
```

### 3. 调整等待时间

| 参数 | 默认值 | 用途 |
| --- | ---: | --- |
| `--base-ms` | 10000 | 启动任务时的常规等待时间 |
| `--early-ms` | 1000 | 预测为长任务时的等待时间 |
| `--read-ms` | 30000 | 读取结果时等待进程退出的最长时间 |

FastWait 在同一服务进程里按工作目录和命令类别分组。过去七天内最近三次完整等待都超出预算时，下一次使用短等待。连续三次短等待后，恢复一次常规等待来校准预测。

显式设置的 `wait_ms`、`wait_for` 或 `timeout_ms` 优先。等待时间决定何时返回给 Agent，结束进程用 `session` 的 `kill` 操作。

## 复现实测

在 Windows x64、Python 3.14 和 fastsh 2.0.3 上，集成测试连续启动四个各等待 10.7 秒的进程。四次都通过原会话取回结果，第四次把控制权交还给 Agent 的时间提前了约 9 秒。

| 会话启动 | 第 1 次 | 第 2 次 | 第 3 次 | 第 4 次 |
| --- | ---: | ---: | ---: | ---: |
| 前台等待 | 10.039 s | 10.035 s | 10.029 s | **1.028 s** |

在源码目录运行以下命令。集成测试需要安装 fastsh，且 `python` 在 PATH 中。

```console
python -m unittest discover -s tests
python tests/live_fastsh.py --real
python bundle.py
python tests/live_fastsh.py --archive dist/fasttrace.pyz
```

`bundle.py` 生成单文件程序 `dist/fasttrace.pyz` 和源码包 `dist/fasttrace-source.zip`。

<details>
<summary>报告如何计算回放和并发模拟</summary>

- **FastWait 回放**按时间顺序处理 Antigravity 的 `run_command`，只选取等待设置与 `--base-ms` 一致的样本。同一会话库内按命令类别分组，每次只利用当时可观察的历史。命中率等于实际超过常规预算的次数除以建议提前返回的次数。
- **搜索模拟**按发出查询的模型步骤分组，保留各请求的就绪时间、先后次序和实测运行时长，有空闲位置时发出下一条查询。服务限流和网络争用会影响实际效果。
- **时间统计**按最近秩法计算中位数和 P95。多条命令可能重叠，评估端到端收益时还要看下一步工作是否依赖当前结果。

</details>
