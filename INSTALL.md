# 阿辉的产品文字修复 · 安装入口 / Agent installation

When asked to install this ZIP, follow this file. Default to Codex. For another host, detect its native skill directory and image editing tools, then follow HOST-ADAPTER.md.

用户说“帮我安装这个技能”时，由接收 ZIP 的 Agent 完成以下工作。把整个包完整解压到技能目录外的临时位置，在解压根目录执行。只注册 `ahui-product-text-repair` 一个技能。不要把整个解压目录注册为技能，也不要在临时目录直接长期使用。

1. 确认当前宿主、实际技能搜索路径和可用 Python 3.11+。Windows 可用 `py -3` 或 `python`，macOS / Linux 可用 `python3`，优先使用宿主已有运行时。下文的 `python` 均指选中的解释器。路径含空格时作为一个参数传递。
2. **Codex 默认运行** `python -I -X utf8 install.py`。优先沿用已有安装位置。检查 `$CODEX_HOME/skills`（未设置时为 `~/.codex/skills`）及 `~/.agents/skills`。首次安装默认使用前者。如果宿主实际只扫描其他位置，或检测到多份独立安装，按宿主当前启用的用户级技能父目录显式指定 `--skills-dir "绝对路径"`。遇到目录链接先核实真实指向，勿覆盖无关目录。
3. **其他 Agent** 先读 `HOST-ADAPTER.md`，自动发现该宿主的专用技能父目录，运行 `python -I -X utf8 install.py --host other --skills-dir "绝对路径"`。仅在非 Codex 安装副本的入口末尾附加接口说明，原文全部保留。若与 Codex 共用一个目录，保持 Codex 原版，另在该宿主的专用技能绑定中加载适配说明。宿主需要额外注册时按本机规范完成，保持资源相对路径。对只能导入原生扩展的宿主，在其支持范围内把入口和资源映射为持久技能，将脚本放到可执行的工作环境。
4. 安装器先按 `manifest.json` 验证文件。原技能未标版本号，以五个源文件的实际内容识别同版，其他宿主也比对适配说明。相同则跳过，检测到本系列更晚的发布记录时保留新版。旧名 `ahui-product-repair`（阿辉的产品修复）和同名旧内容均支持自动升级，先在技能父目录的上一级保存独立备份，再整目录替换。安装器会输出实际路径。勿重新启用备份。若宿主限制脚本运行，使用其文件工具按同一清单校验、比较、备份、替换并复核。无法完成持久安装时说明原因。
5. **检查运行环境**。运行 `python -X utf8 -c "import sys,sqlite3,PIL; from PIL import Image,ImageCms,ImageOps; assert sys.version_info >= (3,11) and int(PIL.__version__.split('.')[0]) >= 11"`。缺依赖时按宿主权限优先用已有环境或在技能目录外创建专用虚拟环境（`python -m venv "环境路径"`），用该环境的解释器执行 `-m pip install "Pillow>=11"` 并复查。Windows 解释器位于 `Scripts/python.exe`，其他系统为 `bin/python`。按宿主方式持久绑定该运行时供以后调用。不要更改系统 Python。没有可用 Python 时优先查找宿主托管运行时，无法配置则说明依赖缺口。
6. **验证**。从安装目录读回入口、提示词和 HTML 模板，用选定解释器执行 `python -X utf8 "安装目录/scripts/patch.py" --help`，确认有 prepare、crop-reference、compose 和 preview。刷新本机技能列表或按宿主机制重新加载，核对名称和可发现性。检查当前账户的看图和双图编辑能力，安装时无需发图或付费试生成。若需新会话生效或能力缺失，明确区分文件已安装、技能已加载及能否实际生图。成功后使用 SKILL.md 开头的介绍与用法。
