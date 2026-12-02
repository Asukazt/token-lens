# Token Lens · 用量账本

<p>
  <a href="https://github.com/Asukazt/token-lens/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/Asukazt/token-lens?sort=semver&display_name=tag&color=2ea44f"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/Asukazt/token-lens?color=blue"></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows-0078D4?logo=windows">
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white">
  <a href="https://github.com/Asukazt/token-lens/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/Asukazt/token-lens/total?color=orange"></a>
</p>

<img src="logo.png" width="88" align="right" alt="Token Lens">

Windows 上运行的 Codex 插件（`api-balance@local`）：余额悬浮窗、逐会话 token 账本、模型费用估算与分时计价。

## 本次更新（2026-12-02 · v2.2.2）

- **修复数据目录选择**：优先使用 `API_BALANCE_DATA_DIR`；未设置时，若 `%USERPROFILE%\.codex\token-lens\config.json` 已存在则沿用该目录，首次安装仍使用插件目录。原配置和历史不会再因目录选错而看起来消失。
- **修正 MCP 版本上报**：服务端版本改为从插件清单读取，不再固定上报旧版本。
- **确认可见后才报告打开**：悬浮窗只有在确认主机窗口和原生窗口均可见时才返回「已打开」。从资源管理器启动 `widget.cmd` 时，可接替因找不到 Codex 窗口而留在隔离状态的旧实例。
- **补充回归测试**：覆盖数据目录选择、版本读取和悬浮窗可见状态。

## 历史更新（2026-11-30 · v2.2.1）

- **两种币种同时显示**：总览并列展示站点返回的美元余额与本机人民币估费，不再出现「币种不同」提示；两处金额各按自身币种的原数值展示，不套用汇率换算。
- **界面视觉统一**：双主题共用一套色彩变量，图表刻度、开关、底栏图标和设置表单重新对齐，数字与金额格式统一。
- **修复深色界面文字白点**：深色折叠小窗和用量页的高对比文字不再出现边缘白点，圆角和背景纹理保留。
- **可指定本机数据目录**：设置环境变量 `API_BALANCE_DATA_DIR` 即可把配置、缓存和余额历史放到仓库之外的目录，方便源码运行时保持工作区干净。从仓库直接启动悬浮窗后，右键菜单「重新加载界面」可载入最新代码改动。

## 历史更新（2026-11-30 · v2.2.0）

- **昼夜主题**：标题栏太阳／月亮按钮或悬浮窗右键菜单切换日间／夜间主题，选择写入配置，重启后保留。
- **界面重做**：统一圆角卡片与底部导航栏，总览页改为余额卡片加「本对话／今日」费用卡片，点卡片直达对话页或用量页。
- **悬停反馈**：页签、标题栏按钮和费用卡片悬停高亮，鼠标停在七日图柱上显示当天日期、token 数与轮次。
- **保留未保存输入**：切换主题时沿用现有输入框，设置页填了一半的内容不会丢。
- **修复刷新失败**：抓取异常现在能正常显示「刷新失败」，此前错误被延迟回调吞掉。
- **保护配置文件**：配置文件损坏时切换主题或保存位置会提示并放弃写入，不再覆盖原文件。

## 历史更新（2026-11-17 · v2.1.0）

- **缓存命中价按官网实价同步**：阿里云百炼总价格表多数模型只有输入/输出列，此前按脚注「命中按输入价 10%」估算。现在改为读取各模型文档页的「输入（缓存命中）」单价，忙闲分档时同时取闲时价；DeepSeek 与火山方舟仍按各自价格页的忙/闲列解析。
- **首次使用自动解析**：尚未校准的模型第一次出现在对话里时，后台自动请求它自己的官方文档页，抓到后写入 `pricing_cache.json` 并长期复用；请求串行且间隔 2 秒，避免触发官网反爬。
- **失败冷却**：文档页没有缓存价、限速或超时，会记录 12 小时冷却，期间沿用估算值，不会每轮轮询都请求官网。
- **修正缓存列误判**：部分表格行比表头多一列「输出（思考）」，此前被当作缓存价（例如 qwen-plus 显示 2.0 元）。现在只有表头声明缓存列时才采用表格值，否则交给文档页解析。
- **反爬识别**：返回官网验证页时直接判失败，不会把空壳页当价格写进缓存。

## 历史更新（2026-11-13）

- **同一 URL 多分组独立计价**：每个分组独立保存名称、倍率、模型价格和闲时配置，可新建、复制、删除和分页切换。已关联的 API Key 通过本机指纹选择分组；同一 Key 对应多个实际分组时仍需手动切换，无法仅凭 URL 自动判断服务端分组。
- **按分组管理模型价格**：在「设置 → 计费 → 模型价格」查看当前自定义分组的已保存模型，编辑标准单价及已有闲时单价。价格按人民币／百万 token 展示，尚未乘分组倍率；列表随分组切换更新，已打开的编辑页固定原分组。
- **删除模型定价**：确认后仅移除目标分组内该模型的标准价和闲时配置，保留其他模型、分组及凭据。取消或写入失败时保留编辑内容。
- **小窗文字优化**：保持 118×30 尺寸，分组名加粗、倍率独立右对齐，长名称省略显示；未确定分组时提示选组。
- **历史估费快照**：已观察到且有可用价格的轮次保存计价快照，后续切组或改价不重算这些轮次。旧记录只能采用首次建立快照时的估算，无法据此追溯真实扣费；平台账单仍是实际费用依据。

## 界面预览

<table>
  <tr>
    <td align="center"><img src="screenshots/01-overview.png" width="250" alt="总览"><br><sub><b>总览</b> · 余额、近 7 天消耗、当前模型</sub></td>
    <td align="center"><img src="screenshots/02-conversations.png" width="250" alt="对话"><br><sub><b>对话</b> · 逐会话 token 账本（标题已打码）</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="screenshots/03-usage.png" width="250" alt="用量"><br><sub><b>用量</b> · 每日消耗、模型分布</sub></td>
    <td align="center"><img src="screenshots/04-settings.png" width="250" alt="设置"><br><sub><b>设置</b> · 计费倍率、闲时计价、刷新频率</sub></td>
  </tr>
</table>

以上为浅色主题界面（点击标题栏月亮图标或右键菜单可切回夜间主题）。截图使用演示数据，不含真实账号、密钥或站点地址。

## 下载

本次更新已合入 `main` 源码，获取本次新增功能请克隆本仓库：

```powershell
git clone https://github.com/Asukazt/token-lens.git
cd token-lens
```

也可使用仓库的 **Code → Download ZIP**，或直接下载 **Releases** 页的发布包，解压后进入项目根目录：

- 发布包：[v2.2.2 · Token Lens 2.2.2](https://github.com/Asukazt/token-lens/releases/tag/v2.2.2)（`token-lens-2.2.2.zip`）
- 全部版本：[Releases](https://github.com/Asukazt/token-lens/releases)

## 安装

1. 将克隆或解压后的项目放到准备长期保留的目录（安装后请不要移动该目录）。
2. 双击 `install.cmd`，或在 PowerShell 中运行：

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
   ```

3. 重启 Codex，在设置的插件页启用 **Token Lens · 用量账本**。

安装脚本会优先查找 Codex 自带的 Python，其次使用 PATH 中的 Python；随后按你的电脑生成 `.mcp.json`，注册名为 `local` 的本地市场并安装 `api-balance@local`。生成的路径文件不受 Git 跟踪。

> 若你已经有其他名为 `local` 的本地市场，请先确认是否需要把来源切换到此目录。本包需要先运行安装脚本，不支持直接把 GitHub 地址当作已准备好的插件市场安装。

## 环境要求

- Windows
- Python 3.10+
- `tkinter`、`Pillow`（缺少 Pillow 时执行 `python -m pip install -r requirements.txt`）

## 使用

- 在对话中询问余额、用量，或打开／关闭悬浮窗。
- 如果悬浮窗没有出现，先还原 Codex 窗口，再从 Windows 资源管理器双击 `plugins\api-balance\widget.cmd`。它可以接替找不到 Codex 窗口的旧实例。启动器优先使用 `API_BALANCE_DATA_DIR`，否则在 `%USERPROFILE%\.codex\token-lens\config.json` 存在时使用该目录。
- 悬浮窗包含总览、对话、用量和设置四个页签。
- 点击标题栏的太阳／月亮图标，或在悬浮窗右键菜单切换日间／夜间主题。主题会在重启后保留。
- 点击总览的费用卡片可打开对话或用量页。鼠标悬停在七日图的柱上可查看当天的 token 数和轮次。
- 在设置中填写自己的 API 地址和密钥，按需配置阿里云或火山引擎账单权限。
- 支持自定义模型单价、倍率、闲时时段和周末计价；显示费用是估算值。
- 同一 API 地址的计价分组独立保存。切换或删除分组不会修改 API Key；不同站点使用各自的价格，不复用其他站点的倍率。
- 本机配置由设置页保存，也可以把 `plugins/api-balance/config.example.json` 复制为同目录下的 `config.json` 后自行填写。示例凭据均为空，不包含任何真实配置。

默认会从本机 `~/.codex/config.toml` 读取中转接口配置，并读取本机 Codex 会话日志统计 token。若希望关闭配置继承，可设置 `relay.inherit` 为 `false`，同时清空 `relay.base_url` 和 `relay.api_key`。

## 检查与卸载

```powershell
# 只生成本地启动配置并检查 Python，暂不注册到 Codex
.\install.ps1 -PrepareOnly

# 离线自检，不需要填写密钥
python -B .\check.py

# 分组、模型价格、设置及窗口行为回归测试
python -B -m unittest discover -s .\plugins\api-balance -p "test_*.py" -v

# 卸载插件
codex plugin remove api-balance@local
```

检查会使用合成数据和临时配置，不需要查询真实余额或调用计费接口。`-PrepareOnly` 仅生成本机 `.mcp.json` 并检查运行依赖，不注册插件。

## 数据与隐私

发布包使用白名单打包，**不包含** API Key、AccessKey、本地 `config.json`、Codex 配置、账单缓存、余额历史、会话日志、窗口状态、运行日志或截图。

运行时，余额查询会向你配置的 API／云厂商发送相应认证信息；价格同步会访问厂商公开价格页，节假日同步会访问 `timor.tech`。会话统计在本机计算。凭据以明文保存在本机配置文件中，请妥善保护文件权限。

`.gitignore` 会忽略本地配置及其备份、生成的 `.mcp.json`、日志、余额与用量记录、缓存、窗口状态和个人快捷方式。不要提交或分享这些文件；仅复制脱敏的 `config.example.json`，提交前仍应检查暂存文件清单与内容。

## 许可

[MIT](LICENSE)
