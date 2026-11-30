# 数图预约 V6.5 - 河北农业大学图书馆座位预约工具

## 快速开始

```bash
pip install -r requirements.txt
playwright install chromium
python main.py
```

## 功能

- **手动选座** — 选择分区、日期、时段和可用座位后预约
- **多天预约** — 先按预览条件选座，再通过快捷方案自由组合多个日期与时段
- **单日多时段** — 单日可选择多个时段，提交时按顺序为同一天的多个时段创建预约
- **自动 Cookie 管理** — Playwright 驱动系统 Edge 登录，自动保存 Cookie
- **网络模式** — 校外也能用：自动（默认，启动时探测直连是否通）、校园网直连、WebVPN 代理，见下方“网络模式”
- **快捷操作** — `F5` 刷新，`Ctrl+Enter` 提交当前预约
- **座位筛选** — 可即时切换“仅显示可用座位”，偏好会自动保存
- **预约记录** — 查看指定日期的预约记录，支持单条 / 批量取消
- **服务端联动** — 启动时校验授权密钥（服务端有最低客户端版本校验），提交预约前查询封禁状态，预约成功后上报日志
- **公告查看** — 一键查看最新与历史公告

## 网络模式

在「设置」里切换，保存后立即生效（会重新加载该模式已保存的会话，没有则需重新登录）：

- **自动（默认）** — 启动时探测直连 ehall 是否通，通则直连，不通则走 WebVPN。
- **校园网直连** — 直接访问 `ehall.hebau.edu.cn`，适合在校园网内使用。
- **WebVPN 代理** — 经学校 WebVPN（`webvpn3.hebau.edu.cn`）访问，适合校外、手机流量等场景。
  登录在浏览器里完成统一身份认证，程序登录后会先打开座位应用页建立子系统会话再取 Cookie；
  代理 token 与 Cookie 分别保存在 `config.json` 与 `cookies-webvpn.json`，与直连模式互不干扰。
  原型验证见 `tools/webvpn_probe_browser.py`（2026-11-30 实测 5/5 只读接口全通）。

## 依赖

客户端：

- Python 3.10+
- requests
- ttkbootstrap
- playwright

服务端与后台前端依赖见 `server/requirements.txt` 与 `server/frontend/package.json`，部署说明见 `server/README.md`。学校 e-hall 接口说明见 `API.md`。

## 文件说明

```
数图预约/
├── main.py                  # 入口（密钥对话框 → 主界面）
├── lib/
│   ├── config.py            # 配置管理
│   ├── api_client.py        # API 客户端
│   ├── async_api.py         # 后台线程适配器
│   ├── control_server.py    # 授权/封禁/日志服务通信
│   ├── storage.py           # 数据目录与加密 JSON 读写
│   ├── app_logging.py       # 滚动日志
│   ├── sub_floor_fallback.py# 分区兜底映射
│   ├── widgets.py           # 日志面板 / 状态栏 / 座位网格
│   ├── booking_flow.py      # 批量预约状态机
│   ├── dialogs.py           # 密钥验证弹窗
│   └── gui.py               # GUI 主界面 (BookingApp)
├── server/                  # 授权/日志/后台管理服务端（见 server/README.md）
│   ├── app.py               # 路由与 SPA 托管
│   ├── db.py                # 建表与数据访问
│   ├── auth.py              # 管理员密码哈希与 JWT
│   ├── config.py            # 环境变量配置
│   ├── migrations/          # 数据库迁移脚本
│   └── frontend/            # Vue3 后台管理前端
├── tests/                   # 单元测试
├── API.md                   # 学校 e-hall 接口文档
├── requirements.txt         # 客户端依赖
├── requirements-dev.txt     # 开发依赖
├── pyproject.toml
└── 数图预约V6.0.spec         # PyInstaller 打包配置
```

运行数据保存在当前用户的应用数据目录中。Windows 默认为
`%LOCALAPPDATA%\数图预约`，其中包含配置、Cookie、用户资料和滚动日志。
旧版本放在程序目录中的数据仍可自动读取。

单日预约支持选择多个时段。选择多个时段后，客户端会分别查询每个时段的座位，并只显示
所有所选时段都空闲的座位；提交时会按顺序为同一天的多个时段创建预约。

## 开发检查

```bash
pip install -r requirements-dev.txt
ruff check main.py lib server tests
pytest
cd server/frontend && npm ci && npm run build
```

## 用户信息 (user_profile.json)

```json
{
  "USER_ID": "学号",
  "USER_NAME": "姓名",
  "DEPT_CODE": "",
  "DEPT_NAME": "学院",
  "PHONE_NUMBER": "手机号",
  "SCHOOL_DISTRICT_CODE": "1",
  "SCHOOL_DISTRICT": "东校区",
  "LOCATION": "二层、三层",
  "PLACE_NAME": "东校区数字化图书馆"
}
```
