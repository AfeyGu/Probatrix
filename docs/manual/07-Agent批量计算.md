# Agent 批量计算

Agent 指在本机运行的自动化脚本或 AI 助手。它可以把几十跑楼梯、几十根梁的参数成批填进你正开着的工程并算好，你只需在顶栏点一次「允许编辑」。这一篇讲怎么让脚本接进来，人在用 Windows 桌面版（双击 `Probatrix.exe`）；浏览器版 `probatrix serve` 没有这项协作，只有人自己编辑。

## 1. 谁在编辑

同一时刻只有一个编辑者。平时是你，参数随手改，改动会同步进软件里的当前工程（`.pbproj` 仍要你自己保存）。Agent 要改，先申请，由你放行一次；放行后你暂时退到观察席。

Agent 宣布完成时顶栏只改一行提示——编辑权**不会**自动还给你，仍要点「收回编辑权」才恢复可编辑，在此之前界面一直是只读的。

## 2. 一次交接的过程

1. **申请**：Agent 提出申请后，顶栏出现「某某 请求编辑「工程名」」，右边是 `允许编辑` 与 `拒绝`。
2. **允许**：点「允许编辑」，这一次授权覆盖它整批的后续写入，不必每加一项再点一次。
   点击时，你正在编辑的改动会先并入软件里的工程，再切换编辑者——草稿与授权一起完成。这只是交接，不是存盘：`.pbproj` 要等你收回编辑权后自己点「保存工程」。
3. 表格草稿在交接前先「应用」或「取消修改」。**Agent 持有编辑权时界面只读**，仍可选中、复制参数，预览、重算及导出。写入工程的控件和表格粘贴会锁定，直到收回编辑权。
4. **完成**：顶栏显示「已完成，可以收回编辑权」，此后它再写会被拒。
5. **收回**：点「收回编辑权」，界面取回它改好的最新工程，参数恢复可填，这时你再自己保存。
6. **拒绝**：还没允许时点「拒绝」，申请作废，你的草稿原样保留，界面从头到尾可编辑。

## 3. 找到这个窗口

桌面版每次启动登记一个实例文件 `%LOCALAPPDATA%\Probatrix\instances\<instance_id>.json`，里面只有 `url`、`instance_id`、`pid`，**不含任何访问凭据**：谁都能读，但读了也只能申请，不能直接写工程。正常关窗会删掉它。

异常退出（例如强制结束进程）会留下陈旧文件，别照着文件里的地址就发请求，按两步核验：

- 只认 `http://127.0.0.1:<port>`：从 `url` 里取出端口，自己拼这个地址，不照抄文件里的整串地址；
- 用这个地址读 `GET /api/agent`，返回 `enabled: true` 且 `instance_id` 与文件一致才算活的；连不上、`enabled: false`、或 `instance_id` 对不上，都是陈旧记录，跳过。

同时开着几个工程窗口时，用同一响应里的 `project_name` 核对要改的是哪一个，**不要见了文件就挑第一个**——挑错窗口，改动会落到别的工程里。

## 4. 接口与约束

1. 读当前工程：`GET /api/agent` 给出 `project_id`，下面申请要带它。这也是核验时拿到的响应，直接复用；同一响应里还有会话状态（`pending` / `active` / `revision`）。
2. 申请：`POST /api/agent/requests`，请求体 `{"project_id": "...", "name": "批量填楼梯"}`，返回 `{"request_id": "...", "token": "..."}`。`name` 是给你在顶栏认出是谁申请用的。
3. 等人放行：轮询 `GET /api/agent`，`active.id` 等于自己的 `request_id` 即拿到编辑权；期间 `pending` 是还在等人点头，核对它同样对得上自己的申请号。若 `pending` 消失或被换成别人的申请号（被拒）、或 `project_id` 变了（你新建或打开了工程），直接退出，别继续空转。
4. 之后的写操作一律带请求头 `Authorization: Bearer <token>`。没有有效授权返回 403；任务已结束再写返回 409。
5. 用 `GET /api/templates` 查模板，用 `GET /api/templates/{template_id}/schema` 查参数名、类型、默认值、单位和可选值。只读派生参数标 `derived: true`。表格标 `type: "table"`，并给出 `columns`、`min_rows` 与 `max_rows`。表格的值是按列字段名填写的有序对象数组，例如 `{"loads": [{"case": "工况 1", "axial": 80, "moment": 0}]}`。
   可编辑数值按字段 `unit` 标注的单位提交。比如跨度字段标 `m`，脚本从图纸读到 `6000 mm` 后应先换算，再提交 `6`。
   这份 schema 是模板加载时从**模板源码里的参数声明**生成的：作者用字段名和 `Field(label=…, unit=…, choices=…, derived=…)` 声明参数，服务端把它转成可读的清单。所以 Agent 查得到每个参数怎么填，**不需要读模板源码**——这是它能照着图纸数据直接填参的原因。取值是否越界不在 schema 里列出，填错时写入会被拒并点名参数。
6. 加计算项：`POST /api/agent/items`

   ```json
   {
     "template_id": "stair.calc",
     "shared": {"d": 150, "n": 10, "B": 1200},
     "items": [
       {"id": "stair-01", "name": "楼梯 1", "params": {"a": 280}},
       {"id": "stair-02", "name": "楼梯 2", "params": {"a": 300}}
     ]
   }
   ```

   `shared` 放整批相同的参数，`items` 每项只写自己不同的（同名键以该项为准）；服务端合并成每项都完整的参数，与你在界面上填的一样。返回每项一条摘要：`id`、`ok`、`all_ok`、`max_ratio`、`checks`、`metrics`。`all_ok` 为 `false` 只说明有一项验算不满足，计算本身成功、也照样进了工程，可以接着改参数再算；`null` 表示该模板没有验算项（不适用）。
7. 用 `PATCH /api/agent/items/{id}` 改一项再重算，请求体为 `{"params": {...}, "name": "可选"}`。只传要改的键，其余沿用原值。提交表格参数会替换该项的整张表。若返回 409「请先在界面复核模板改动和表格参数」，该项须先由用户复核。
8. 用 `DELETE /api/agent/items/{id}` 删除一项。先从 `GET /api/project` 的 `items` 或新增响应中确认目标 ID，请求沿用第 4 步的授权头，请求体留空。成功时同时移除该项及其缓存结果，返回 HTTP 200，响应包含被删除的 `id` 和更新后的工程版本 `revision`。目标 ID 不存在时返回 404，同一 ID 对应多项时返回 409。收回编辑权后点「保存工程」，将删除写入 `.pbproj`。
9. 收工时调用 `POST /api/agent/finish`。顶栏提示任务完成，点「收回编辑权」后即可恢复编辑。

接口还有一份机器可读的完整清单：`GET <窗口地址>/openapi.json` 列出全部端点的请求体与字段结构，浏览器打开 `GET /docs` 可以直接试调用。本节的流程讲的是「为什么按这个顺序走」，字段细节以那份清单为准。

写入时守住这几条：

- 拼错的参数名、模板自己算出的只读派生参数、类型或取值范围不对的值，一律拒绝，并点名是哪一项哪个参数。
- **整批要么全写进去，要么一条都不写**：中途任何一项失败，前面算好的不会留在工程里。
- 自定义 `id` 用 1～64 个字符，只许字母、数字、短横线、下划线；同一批次内不许重复。
- 与工程里已有 `id` 撞上返回 409「计算项 ID 已存在」。先用 `GET /api/project` 核对那一项是真的在，还是上一次请求其实已经写进去了，再决定是否换 id——盲目重试会写出重复项。
- 模板本身报错时，Agent 只收到一句摘要（如「楼梯 1：计算出错」），完整 traceback 留在桌面窗口里给你排查。

HTTP 接口提供的是模板清单、参数 schema、计算结果和工程数据。Agent 还能读到本机哪些文件（例如 `examples/` 里的模板源码），取决于它自己的运行环境和你的授权，软件不提供操作系统级的隔离。

### 批量试算与摘要

桌面版和浏览器版都可调用 `POST /api/run` 或 `POST /api/run-batch` 做只读试算。脚本可直接提交参数并读取结果。设置 `"strict": true` 时，试算也会拒绝未知参数名、只读派生键和不合规的值。

批量试算默认返回 HTML 正文。只取验算数据时，在 `POST /api/run-batch` 请求顶层设 `"include_html": false`。

```json
{
  "template_id": "stair.calc",
  "include_html": false,
  "strict": true,
  "items": [
    {"template_id": "stair.calc", "name": "楼梯 1", "params": {"a": 280, "n": 10}},
    {"template_id": "stair.calc", "name": "楼梯 2", "params": {"a": 300, "n": 10}}
  ]
}
```

每项的 `template_id` 要与批次一致，所填的名称在同一批内要唯一。响应的 `results` 按输入顺序排列，填了名称的项以名称作为 `id`。模板不符或结果标识重复时返回 422。

摘要响应省去每项的 `html` 字段，保留 `id`、验算结论、比值、指标、派生值和错误信息。服务端仍会执行模板并生成正文，省去的是响应中的正文数据。

## 5. 一个能跑的例子

在桌面版 Probatrix 新建一个空白工程，确认模板列表里有「板式楼梯计算」，再把下面的代码存成 `agent_fill.py` 并运行。脚本核验实例并申请编辑权。点「允许编辑」后，它会添加两跑楼梯，打印验算结论，改宽第一跑，然后删除本次刚添加的第二跑来演示删除接口。点「拒绝」时脚本会退出。

```python
"""让 Agent 往 Probatrix 桌面版当前工程批量填参数（Python 标准库，复制即用）。"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

TEMPLATE = "stair.calc"                          # 换成本工程的模板，见 GET /api/templates
COMMON = {"d": 150, "n": 10, "B": 1200}          # 整批相同的参数
ITEMS = [("stair-01", "楼梯 1", {"a": 280}),      # id、名称、本项独有的参数
         ("stair-02", "楼梯 2", {"a": 300})]


def call(url, method="GET", body=None, token=None):
    """发一个 JSON 请求；被拒时把服务端的中文说明原样抛出来。"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(err.read().decode("utf-8", "replace")) from None


def find_desktop(project_name=""):
    """核验实例登记，返回 (本机地址, 该窗口的 GET /api/agent 响应)。"""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise SystemExit("找不到 LOCALAPPDATA，请在 Windows 上运行。")
    live, seen = [], []
    for path in sorted((Path(local) / "Probatrix" / "instances").glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            port = urlsplit(record["url"]).port     # 只认本机回环，不照抄登记里的地址
            if not port:
                continue                            # 登记里没有端口：坏文件，跳过
            base = "http://127.0.0.1:%d" % port
            status = call(base + "/api/agent")
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            continue                                # 字段缺失或连不上：陈旧登记，跳过
        if not status.get("enabled") or status["instance_id"] != record["instance_id"]:
            continue                                # 端口被别的进程占用，同样按陈旧处理
        seen.append(status["project_name"])
        if not project_name or status["project_name"] == project_name:
            live.append((base, status))
    if len(live) != 1:
        raise SystemExit("没有唯一匹配的工程（现存 %s），请关掉多余窗口，"
                         "或在命令行带上工程名再跑。" % (seen or "无"))
    return live[0]


base, status = find_desktop(sys.argv[1] if len(sys.argv) > 1 else "")
project_id = status["project_id"]                # 核验时已读到，直接复用
request = call(base + "/api/agent/requests", "POST",
               {"project_id": project_id, "name": "Python 示例脚本"})
token = request["token"]
print("已申请编辑权（申请号 %s），请在顶栏点「允许编辑」…" % request["request_id"])

while True:                                      # 等人工放行
    now = call(base + "/api/agent")
    if now["project_id"] != project_id:
        raise SystemExit("工程已切换，退出。")
    if now["active"] and now["active"]["id"] == request["request_id"]:
        break
    pending = now["pending"]
    if not pending or pending["id"] != request["request_id"]:
        raise SystemExit("申请已被拒绝或替换，退出。")
    time.sleep(2)

added = call(base + "/api/agent/items", "POST", {
    "template_id": TEMPLATE,
    "shared": COMMON,
    "items": [{"id": i, "name": n, "params": p} for i, n, p in ITEMS],
}, token)
for item in added["items"]:
    print("%-10s %s  最大比值 %.3f  %s" % (
        item["id"], item["name"], item["max_ratio"],
        "全部满足" if item["all_ok"] else "有验算不满足"))

first = ITEMS[0][0]
again = call(base + "/api/agent/items/" + first, "PATCH", {"params": {"a": 320}}, token)
print("%s 改 a=320 后最大比值 %.3f" % (first, again["item"]["max_ratio"]))

second = added["items"][1]["id"]
deleted = call(base + "/api/agent/items/" + second, "DELETE", token=token)
print("已删除本次添加的演示项 %s（工程版本 %s）" % (deleted["id"], deleted["revision"]))

call(base + "/api/agent/finish", "POST", None, token)
print("已提交完成。页面仍只读，核对后点「收回编辑权」，再自行保存工程。")
```

## 6. 常见问题

| 现象 | 原因与处理 |
|---|---|
| 顶栏一直不出现「请求编辑」 | Agent 找错了窗口，或本地服务不是桌面版。核对实例文件的端口能否打开，以及 `GET /api/agent` 是否 `enabled: true`。 |
| 「当前工程已有 Agent 申请或授权」 | 同一工程只接受一份申请。先在顶栏处理那一条（允许或拒绝），再重新申请。 |
| 「当前工程已切换，请重新读取工程信息」 | 你在这期间新建或打开了工程，`project_id` 变了。Agent 重读 `GET /api/agent` 再申请。 |
| 返回 403 | 没有有效授权：没带 `Authorization: Bearer <token>`，或 token 不属于这份授权。 |
| 返回 409 且提示任务已结束 | Agent 已宣布完成。剩下的事是你在顶栏点「收回编辑权」。 |
| 「计算项 ID 已存在」 | 先 `GET /api/project` 核对那一项，确认不是上一次请求其实已成功，再换 id 重发。 |
| 删除超时或返回 404 | 用 `GET /api/project` 核对目标 ID。请求超时后，若该项已不在工程中，说明这次删除的目标状态已经达到。 |
| 参数被拒 | 看返回里点名的参数：拼错名字、模板自动算出的只读参数、类型或取值不合规，改掉再发。 |
