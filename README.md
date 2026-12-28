# FastTrace + FastWait

本地分析 Codex 与 Antigravity 的执行记录，并为 fastsh 的非交互命令选择等待时长。两个功能同包发布，可分别使用。Python 3.11 及以上，运行时只用标准库。开发和实测环境为 Windows x64、Python 3.14、fastsh 2.0.3。

## 查看自己的耗时

在存放 `fasttrace.pyz` 的目录运行。使用源码时，把 `python fasttrace.pyz` 换成在项目根目录运行的 `python -m fasttrace`。

```console
python fasttrace.pyz report
python fasttrace.pyz report --days 7 --now --out week.html --json week.json
python fasttrace.pyz report --until 2026-12-28 --days 30 --out month.html
```

默认分析最近 30 个完整的本地自然日，生成 `fasttrace-report.html`。浏览器打开即可，断网也能查看。结束日期不含当天。`--now` 使用截止现在的滚动窗口。文件已存在时换文件名，或用 `--force` 显式覆盖报告。所有计时在 JSON 里以秒表示，策略参数采用毫秒。若数据库不存在或版本不兼容，会标记可见范围，两边均无可用事件时命令返回非零。

| 选项 | 默认读取位置 |
|---|---|
| `--codex-dir` | 用户目录下的 `.codex`，读取 `thread_history_1.sqlite` 和可用的 `logs_2.sqlite` |
| `--ag-dir` | 用户目录下的 `.gemini/antigravity/conversations`，读取 `*.db` |

**隐私**　SQLite 以只读模式打开。解析时在内存中按命令特征粗分类，报告只写入聚合时长、日期、工具和类别计数。分析器不联网，不执行历史命令，不保留对话文本或项目路径。报告仍包含工作日和活动强度，按个人数据管理。数据库结构属于本地实现细节，客户端升级后可能需要更新适配器。

## 启用 FastWait

`serve` 是一个可选的 stdio 入口。它启动本机安装的一个 fastsh 子进程并转发 MCP 消息。启动报告或更新 fastsh 不会开启它。

```console
python fasttrace.pyz serve
python fasttrace.pyz serve --base-ms 10000 --early-ms 1000 --read-ms 30000
```

默认查找 `%LOCALAPPDATA%/fastsh/fastsh.exe`，也支持 `--fastsh` 指定绝对路径。在 MCP 客户端保留原有服务名、环境变量、审批策略和根目录限制，将 fastsh 的启动命令换成 Python 绝对路径，参数依次为归档绝对路径、`serve` 和原本的 `--root` 等受支持选项。示例只展示需要替换的两个字段，请根据本机文件位置调整。

```json
{
  "command": "C:/path/to/python.exe",
  "args": ["C:/path/to/fasttrace.pyz", "serve", "--root", "D:/project"]
}
```

先结束或取回未完成任务，随后重新连接服务。切换进程不会迁移 fastsh 会话。回退时恢复原命令和参数。这里使用的是 fastsh 会话能力，客户端原生的 `run_command` 和 `search_web` 不会改变。

### 用法

向现有的 `session` 工具明确传入 `fastwait: true`。适用于运行期间有其他工作可做、允许继续执行的命令。

```json
{"action":"start","cmd":"python -m unittest discover -s tests","cwd":"D:/project","fastwait":true}
```

收到 `still running` 后用原会话编号取结果。不要再次启动同一命令。

```json
{"action":"read","id":"s1","fastwait":true}
```

- 默认用 `wait_for="@exit"` 等待至多 10 秒。同一服务进程内按工作目录和命令类别分组。过去 7 天最近 3 次达到完整预算后仍在运行，就对下一次使用 1 秒的等待预算。输出里保留原生会话编号、进度和退出状态。
- 早返回的会话不直接当作长命令学习。连续 3 次提前返回后重新按正常预算采样。如果在正常预算内从同一会话读到已退出，会降低继续提前返回的倾向。历史仅在内存中保存，进程关闭后清空。
- 配合 `fastwait` 的 `read` 最多等 30 秒。运行时间更长可继续读取，停止时用原生 `kill`。等待上限只决定响应何时返回，**不会自动停止进程**。需要强制运行期限时，继续使用带 `timeout_ms` 的原生 `run`。
- 没有打开 `fastwait` 时按原样传递。手动给出 `timeout_ms`、`wait_for` 或 `wait_ms` 优先。交互式 REPL 和开发服务器应自行设定就绪条件。包装器不自动重试、不发起额外轮询，不提供新权限。fastsh 本身的日志、网络、工作区及权限行为仍适用。

## 如何解释数据

- **Codex**　调用跨度减去 `durationMs`。仅当时间窗内能唯一配对审核起止事件时才单独统计。日志轮转后可能没有匹配。时间关联不足以把全部差值归给审批。
- **FastWait 回放**　只选择 Antigravity 中与 `--base-ms` 匹配的原生命令。每次预测只用同一会话库、同类、已达到可观察时点的历史样本。命中率分母是触发建议的次数。提前返回上限不计模型推理、额外取结果和命令依赖。回放以历史实际时长为标签，在线包装器只能看到已返回的响应，分组和再采样方式不同。线上效果需独立测量。
- **搜索**　按前一模型步骤分组，保留每次就绪时间和实测运行时长，模拟两路和三路并发。模型间的依赖、服务限流及费用不在模拟内。
- **边界**　会话库中相同时间戳和调用摘要的快照会去重。时间分位数使用最近秩法。多个调用可能重叠，累计跨度不能直接折算成节省工时。

## 验证与打包

在解压后的项目根目录执行。前一个测试只用临时数据。后两个集成测试要有 fastsh 和 PATH 中的 Python，会在临时目录发起真实的 echo、短时等待和结束会话操作。

```console
python -m unittest discover -s tests
python tests/live_fastsh.py
python tests/live_fastsh.py --real
python bundle.py
python tests/live_fastsh.py --archive dist/fasttrace.pyz
```

`bundle.py` 按文件清单生成 `dist/fasttrace.pyz` 和 `dist/fasttrace-source.zip`，不打包任何本地记录、报告或 fastsh 可执行文件。
