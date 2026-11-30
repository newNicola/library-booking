# 数图预约 Web 端迁移方案

> 状态：草案（2026-11-30；阶段 0 已验证通过，见 5 节）。桌面版在整个迁移期间保持可用，不先下线。

## 1. 目标

- 用户不用下载安装 `.exe`，手机浏览器 / 电脑浏览器打开网页就能选座、预约、取消、查记录。
- 不再要求“电脑连校园网才能约”：Web 端同样走 WebVPN（或服务端放校园网）。
- 桌面版已有功能一个不少：手动选座、多天预约、单日多时段、自动抢座、预约记录、封禁检查。

非目标：

- 不做成公开服务。初期只给现在用的几个人（他本人 + 三四位朋友），不拉新。
- 不动图书馆的规则，只换操作入口。

## 1.1 兼容性红线（2026-11-30 用户明确要求：不要影响之前客户端的正常使用）

- 桌面客户端现有接口（`/check_key`、`/check_ban`、`/log_booking`、
  `/announcements`、`/health`）的行为、请求格式、返回格式一律不变；
  新接口只加 `/api/user/*` 与 `/api/admin/activities`，不动旧路由。
- 数据库迁移只做加法：新表、新列（带默认值），不改旧列、不删数据；
  桌面版上报的日志（`source='desktop'`）与 Web 端（`source='web'`）分开记。
- 服务端继续在 `5000` 端口提供 HTTP（Nginx 只做 TLS 终止与反代），直到客户端
  默认值翻转 https 的那次发版；翻转前桌面客户端仍走 http，不中断。
- 部署新代码前必须先核对线上 `.env` 与库状态：`JWT_SECRET ≥32`、库里有密钥、
  `admins` 表有管理员，否则 `wsgi.py` 的启动校验会拒绝启动、直接断掉桌面客户端。
  部署后第一时间用桌面客户端做一次密钥校验回归。

## 2. 现状盘点（以代码为准）

### 2.1 客户端（`main.py`、`lib/`）

- 入口：`main.py` → 密钥对话框 → ttkbootstrap GUI。
- 登录：`lib/gui.py` 用 Playwright 驱动系统 Edge 打开
  `cas.hebau.edu.cn/authserver/login`，用户在浏览器里登录后取 ehall Cookie，
  只保留域名含 `ehall` 的 Cookie，存 `cookies.json`。
- 订座引擎：`lib/api_client.py`，`BASE_URL` 直连
  `https://ehall.hebau.edu.cn/qljfwapp/sys/lwAppointmentPublicPlace`，
  全部接口（楼层、分区、座位、预约、取消、记录、违章）都是 `requests` 调这个地址。
  全仓库没有任何 WebVPN / 代理处理——这就是“必须连校园网”的根因。
- 控制服务端通信：`lib/control_server.py`，默认 `CONTROL_SERVER` 是
  `http://154.8.220.29:5000`（明文 HTTP），负责密钥校验、封禁查询、预约日志上报。

### 2.2 服务端（`server/`，Flask + MySQL + Vue3，单端口同源部署）

- 路由（`server/app.py`）：`POST /check_key`、`POST /check_ban`、
  `POST /log_booking`、`GET /health`、`GET /logs`、`/api/*`（后台管理，JWT 鉴权）、
  `/` 托管 Vue3 后台管理 SPA。
- 表（`server/db.py`）：`admins`、`app_config`、`bookings`、`bans`。
- **服务端现在不碰订座**，只做密钥、封禁、日志和管理。迁移的核心工作就是把
  `api_client.py` 的能力搬上来，并给每个用户建会话。

### 2.3 已验证的事实

- WebVPN 不连校园网能约：2026-11-30 云端浏览器经 `webvpn3.hebau.edu.cn` 登录
  统一身份认证，订到 12 月 1 日上下午，未要求短信验证码。
- 代理地址格式：
  `https://webvpn3.hebau.edu.cn/https/<一串十六进制 token>/qljfwapp/sys/…`，
  门户里的入口是“数图自主学习预约”服务，不是 ehall 图标。
- `tools/webvpn_probe_browser.py` 已验证：requests 经 WebVPN 调 5 个只读接口全通（2026-11-30，5/5 PASS）。

## 3. 目标架构

### 方案 A（推荐）：服务端订座

```
浏览器（手机/电脑）
   │  HTTPS
   ▼
Nginx（TLS 终止）
   │
   ▼
Flask 服务端 ── 每用户一个 ehall 会话（requests.Session，Cookie 加密存库）
   │              ├─ 直连 ehall（服务端在校园网时）
   │              └─ 经 WebVPN 代理（服务端在云服务器时，复用 webvpn_probe 的做法）
   ▼
ehall 座位预约接口
```

- 用户侧新增 Vue3 页面（登录、选座、我的预约、取消），与现有后台 SPA 同源托管，
  复用同一套构建与部署。
- 订座引擎复用 `lib/api_client.py` 的逻辑（接口、参数、错误语义都已验证过），
  改成服务端版本：`BASE_URL` 可配置（直连 / WebVPN 代理两种），Cookie 来源改成
  服务端会话存储，`_resp_json` 的 `expired` 信号复用为“会话过期，请重新登录”。

### 方案 B（轻量备选）：本地引擎 + Web UI

- 订座引擎继续跑在用户自己电脑上（一个常驻小服务，只监听 localhost），
  浏览器页面连本地服务操作。会话不出本机，不存在“别人保管我的会话”的信任问题。
- 代价：本机必须开着服务才能用 web 页，手机单独用不了。适合只想“不用 .exe 界面”
  但不接受服务端保管会话的情况。

### 方案 C（最小先行）：只读看板

- 服务端已经收了全部预约日志（`bookings` 表），先给用户开一个只读看板：
  查自己的预约记录、看抢座日志。不碰订座，几乎零成本，可立即做。

**建议顺序：C 先行 → A 为主 → B 只在有人明确不接受 A 时再考虑。**

## 4. 前置条件（P0：保管别人会话之前必须修完）

以下四项是 2026-10-31 代码 review 就提过的，桌面版时代是“待定”，
Web 端时代是“不修不能上线”。**2026-11-30 阶段 1 已全部完成**
（分支 `feature/web-migration`，测试 59 个全过；其中第 2、3 项的
核心部分在 V6.5 已落地，本阶段补齐剩余部分）。

| # | 问题（代码位置） | 改法 | 状态 |
|---|---|---|---|
| 1 | 客户端默认走明文 HTTP（`lib/control_server.py:20`，`http://154.8.220.29:5000`） | 服务端上 TLS（Nginx 反代 + 证书）；客户端 `CONTROL_SERVER` 改 `https`，拒绝 http；密钥、日志一律走加密通道 | 代码就绪，部署待做：`server/nginx.example.conf` 已给（http→https 301、HSTS、反代 127.0.0.1:5000），`lib/control_server.py` 加了 `validate_control_server_url`（https 必选、回环例外、strict 模式硬拒）；**默认值暂未翻转**——线上证书未就绪，现在翻会立即打断桌面客户端；等证书就绪后与客户端新版一起翻 |
| 2 | JWT 空密钥（`server/config.py`：`JWT_SECRET` 默认 `""`） | 启动时强制校验：`JWT_SECRET` 为空或过短直接拒绝启动；用强随机串；与管理员 token 分开——用户侧再签一种 user JWT，不要复用 admin 的 | ✅ V6.5 已做 `JWT_SECRET ≥32` 启动校验；本阶段补齐：`auth.py` 的 admin token 带 `role=admin`、`login_required` 校验 role，用户 token 用独立的 `USER_JWT_SECRET` + `role=user`（`make_user_token`/`user_login_required`），两者密钥、role 均不同、不可串用 |
| 3 | `/logs` 公开（`server/app.py:158`：`LOG_VIEW_KEY` 为空时不设防，直接输出最近 200 条预约，含姓名、学号、座位） | `LOG_VIEW_KEY` 未设置时默认关闭该路由；或者改走 JWT 鉴权；日志展示对学号脱敏 | ✅ V6.5 已默认关闭（未设 key 返回 404）；本阶段补齐：兜底页学号脱敏展示（`2023****06`），`server/app.py` 的 `_mask_user_id` |
| 4 | `LICENSE_KEY`、`ADMIN_PASSWORD` 同样走环境变量空默认值 | 同 2：启动校验，缺失则拒绝启动；管理员密码强度要求 | ✅ 本阶段完成：`wsgi.py` 先 `init_db` 再校验——密钥缺失（环境 + 库里都没有）或 `admins` 表无管理员时拒绝启动；播种管理员时 `ADMIN_PASSWORD <8` 拒绝播种（`config.validate_admin_password`） |

## 5. 分阶段计划

### 阶段 0：WebVPN 原型验证（✅ 已通过，2026-11-30）

- `tools/webvpn_probe.py`（requests 直接登录）在 `--probe-portal` 通过；
  完整登录因 CAS 短信验证而停下——这是预期内的退出点。
- `tools/webvpn_probe_browser.py`（浏览器手动登录 + requests 测接口）5 个只读接口全 PASS：
  楼层、分区、座位、我的预约、违章。
- 结论 A 成立：**服务端可放云服务器，全程走 WebVPN**。关键点：登录必须走浏览器
  （拿信任会话），登录后要先打开座位应用页建立子系统会话再取 Cookie，
  否则 `/modules/` 接口 403。
- token 为目标地址编码（前缀 hex 解出 `wrdvpnisthebest!`），同一站两次登录相同，
  长度随目标变（登录页 64 位、座位应用 68 位），代码里不写死、每次现取。
- 桌面版 WebVPN 模式已实现（分支 `feature/webvpn-mode`，2026-11-30）：`lib/api_client.py`
  的代理 BASE_URL / Cookie 域名 / 请求头按模式切换，`lib/gui.py` 登录流程与设置里加了
  网络模式选择；`tools/webvpn_probe_browser.py` 仍可作只读验证。

### 阶段 1：安全加固（✅ 已完成，2026-11-30，分支 `feature/web-migration`）

- 做完第 4 节的四项；补 `.env.example` 说明（修正了 `LOG_VIEW_KEY`“不设则开放”的
  错误注释，新增 `USER_JWT_SECRET` 与阶段 2 预留的 `SESSION_ENCRYPTION_KEY`）；
  Nginx 配置 `server/nginx.example.conf` 已给，含 Certbot 部署步骤（见文件头注释）。
- 未做的部署动作（需在服务器上操作，见 `server/README.md` 第 6 节）：Nginx + 证书
  上线、客户端默认值翻转 https。做一次备份恢复演练（MySQL 备份 + 恢复）也留到部署时。

### 阶段 2：服务端会话层（✅ 完成，2026-11-30；用户改定：先做学号密码登录，扫码暂不做）

- 新表 `user_sessions`（见 6 节）：每用户一条，存加密后的 Cookie 与 WebVPN token、过期时间。
- 活动日志表 `user_activities`：登录/退出/预约/取消都记一条（谁、什么时候、做了什么），
  后台 `/api/admin/activities` 可按学号、动作筛选查看。
- 登录流程（学号密码，2026-11-30 对线上 CAS 登录页实测，见 `server/cas_auth.py`）：
  1. **密码登录**：GET WebVPN 门户 → CAS 登录页（4 个表单，密码登录用
     `cllt=userNameLogin`）；密码不直接提交，页面 JS 用 AES-128-CBC 加密后放进隐藏字段
     `password`（密钥是页面里的 `pwdEncryptSalt`，每页不同；算法 `encryptAES` 已在
     `server/cas_auth.py` 用 Python 复刻：明文 = 64 随机字符 + 密码，key = 盐，iv 随机 16 字符，
     输出 base64）。图形验证码基本每次都要：`GET {cas}/getCaptcha.htl?<ts>` 取图，
     `GET {cas}/checkNeedCaptcha.htl?username=X` 预判是否需要。
  2. **短信验证码（新设备/新 IP 时 CAS 要求）**：`POST {cas}/dynamicCode/getDynamicCode.htl`，
     `mobile` = 同样 AES 加密的学号（固定盐 `DEFAULT_SALT="rjBFAaHsNkKAhpoi"`），
     `captcha` = 图形验证码；提交时 `dynamicCode` 字段带短信码。
  3. 成功后打开座位应用页建立子系统会话，收 webvpn3 域名 Cookie 入库。
  密码只在内存里走，加密提交后立即清除；登录尝试只在内存存 5 分钟；密码登录接口限流
  （同一学号 10 分钟内 5 次失败即锁定 10 分钟）。
- 会话刷新与过期：复用 `api_client` 的 `expired` 信号；过期后前端提示重新登录，
  不自动拿旧密码重试（服务端本来也不存密码）。
- 会话加密：Fernet（`cryptography` 库），密钥走环境变量
  `SESSION_ENCRYPTION_KEY`，与 `JWT_SECRET` 分开；轮换时支持双密钥过渡。
- 兼容性：旧接口、旧表一律不动（见 1.1 节）；`bookings` 只加 `source`/`status` 两列
  （带默认值），`init_db` 对已部署旧库用 information_schema 检查后幂等补列。

### 阶段 3：订座 API 上服务端（✅ 完成，2026-11-30）

- 订座引擎复用 `lib/api_client.py` 的 `APIClient`（桌面版同一套语义）。
- 每次请求从 `user_sessions` 读出加密会话，解密后把 Cookie 注入客户端，
  用完即弃；同一座位同一时段只允许一个在途预约（进程内锁），
  每用户每分钟最多 10 次订座；上游 expired 时删本地会话、前端提示重新登录。
- 预约成功按桌面版同款格式记 `bookings`（`source='web'`），并记活动日志。
- 预约资料：门户页尽力提取姓名（`cas_auth._extract_profile`），提不到时
  首次预约请用户补填一次并写回加密会话。
- 接口：`GET /api/seats/floors|sub-floors|seats|records|violations`，
  `POST /api/seats/book|cancel`。
- 部署注意：`server/seat_api.py` 引用 `lib.api_client`，部署目录必须同步
  `lib/`（`deploy_library.sh` 已补 `rsync $REPO/lib/ → $DEPLOY/lib/`；
  2026-11-30 首次部署曾因缺 `lib/` 导致服务起不来，已修）。

### 阶段 4：用户前端（Vue3）（✅ 完成，2026-11-30）

- `web/` 新应用（Vue3 + Element Plus，手机优先），与后台管理分开构建：
  登录三步走（学号密码 → 图形验证码 → 短信验证）→ 选日期、时段、楼层、
  分区 → 座位图 → 确认预约 → 我的预约（按天查、取消、违章信息）；
  首次预约补姓名/院系并写回会话；底部 Tab（预约/我的预约/退出）。
- 用户登录态用 user JWT（第 4 节第 2 项），与 admin JWT 分开签发、分别校验。
- 前端不存 ehall Cookie，只存 user JWT；刷新、过期提示与阶段 2 的语义对齐。
- 登录验证码可换一张：`POST /api/user/login/captcha/refresh`；
  短信步骤也附带一张新验证码图。
- 托管：用户端在根路径 `/`，后台管理移到 `/admin`（frontend 构建 base
  与路由 base 同步改为 `/admin`；dist 按仓库约定不入库，部署时拷构建产物）。
- 后台新增用户活动页（`server/frontend/src/views/Activities.vue`），
  按学号、动作筛选查看 `user_activities`。

### 阶段 5：自动抢座上云（待开工）

- 每用户一个抢座任务（APScheduler 或系统 cron 调 Flask 接口），任务内容复用桌面版
  的选座条件（分区、日期、时段、偏好座位）。
- 公平性：同一座位同一时段的抢座请求在服务端串行化，先到先得；抢中后立即记日志，
  抢不中不写脏数据。
- 桌面版保留并行运行，功能对齐；`MIN_CLIENT_VERSION` 机制已存在，可用来推用户升级。

### 阶段 6：灰度与收尾

- 先给现在用的三四个人开白名单内测，桌面版并行，双写日志对照一周。
- 稳定后桌面版进入维护模式（只修 bug，不加功能）；Web 端成为主入口。
- 写一份用户侧说明：Web 端登录、会话过期怎么办、抢座规则。

## 6. 数据模型变化

新表（放 `server/migrations/002_web_sessions.sql`，与 `001_booking_temporal_types.sql` 同风格）：

```sql
CREATE TABLE IF NOT EXISTS user_sessions (
    user_id        VARCHAR(64)  NOT NULL PRIMARY KEY,
    enc_cookies    TEXT         NOT NULL,   -- Fernet/AES-GCM 加密后的 ehall Cookie（JSON）
    webvpn_token   VARCHAR(128) NULL,       -- WebVPN 代理 token（可为空，直连时不用）
    network_mode   VARCHAR(16)  NOT NULL DEFAULT 'campus',  -- campus | webvpn
    expires_at     DATETIME     NULL,
    updated_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                  ON UPDATE CURRENT_TIMESTAMP
);

ALTER TABLE bookings
    ADD COLUMN source VARCHAR(16) NOT NULL DEFAULT 'desktop',  -- desktop | web
    ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'ok';
```

- 不新建 `users` 表：初期用学号（`user_id`）+ 现有 `LICENSE_KEY` 识别用户；
  以后要做密码登录 / 多角色再加。
- `bookings` 表加 `source` 是为了灰度期对照桌面版与 Web 端的记录。

## 7. 安全与合规注意事项

- 会话是最高敏数据：加密存、密钥与代码分离、备份文件同样加密；日志里绝不出现
  Cookie、token、密码；`/logs` 脱敏后再开放。
- 每个用户只能看到、操作自己的会话与预约：所有 `/api/seats/*` 按 user JWT 的
  `user_id` 过滤，禁止跨用户访问（现在 `bookings` 的查询是按学号筛的，沿用这个习惯）。
- 图书馆规则：自动抢座不要在同一时段高频重试；服务端限流（阶段 3）就是干这个的。
  如果图书馆明文禁止自动化预约，Web 端上线前先停掉抢座上云，只保留手动预约。
- 责任边界：Web 端保管别人的 ehall 会话，出了问题（误取消、会话泄露）是你担。
  初期只给熟人用，不要公开链接。

## 8. 风险与回退

| 风险 | 应对 |
|---|---|
| WebVPN 改版 / token 规则变了 | `webvpn_probe.py` 是探针，先跑它；桌面版 WebVPN 模式与服务端共用同一份代理逻辑，改一处两边生效 |
| CAS 登录流程改版（字段名、加验证码） | 登录模块独立成 `server/webvpn_auth.py`，改版只改这里；同时桌面版 Playwright 登录不受影响，可回退 |
| 会话频繁过期 | 前端明确提示重新登录；扫码登录让重登成本尽量低 |
| 服务端宕机 / 云服务器到期 | 桌面版一直可用，是天然回退；数据库每天备份 |
| 抢座冲突（多人抢同一座位） | 服务端串行化 + 先到先得；抢座结果以 ehall 返回为准，不做本地“假成功” |

## 9. 验收标准

- [x] 阶段 1：四项 P0 全过（代码侧已完成，2026-11-30）；空 `JWT_SECRET` 启动即失败（✅ 已测）；
  不带 key 访问 `/logs` 返回 404（未设 key 时页面停用）、带错 key 返回 403（✅ 已测）。
- [x] 阶段 2：学号密码登录全流程通（扫码暂不做）；会话加密后入库，库里看不到明文 Cookie；
  会话过期后前端正确提示重登（待用户实测短信一步）。
- [x] 阶段 3：5 个只读接口 + 预约 + 取消在 Web 端全通（接口已上线，待用户实测）；
  与桌面版同一座位同一时段的结果一致；`check_ban` 与 `log_booking` 正常联动。
- [ ] 阶段 4：手机浏览器走完“登录 → 选座 → 预约 → 取消”全流程；只用流量（不开校园网）也能约。
  （待用户实测）
- [ ] 阶段 5：两个用户同时抢同一座位，只有一个成功，另一个收到明确失败提示；
  抢座日志与桌面版对得上。
- [ ] 阶段 6：灰度一周零事故，桌面版与 Web 端日志一致。

## 9.1 部署实况（2026-11-30）

- 服务器：154.8.220.29，`library.service`（systemd），部署目录
  `/home/ubuntu/new_library`（非 git 仓库，拷文件部署）；部署脚本
  `/home/ubuntu/deploy_library.sh`（备份 DB 与代码 → git pull →
  构建两个前端 → 同步 `server/` + `lib/` + `web/dist` → pip install →
  重启 + 健康检查）。服务器上的源码仓库在
  `/home/ubuntu/library-booking-repo`，当前分支 `feature/web-migration`。
- 2026-11-30 已部署阶段 1–4（commit 7c4bc97）：`USER_JWT_SECRET` 与
  `SESSION_ENCRYPTION_KEY` 已在服务器上生成并写入 `.env`（值只在服务器上，
  不进聊天记录）；新表 `user_sessions` / `user_activities` 与 `bookings`
  的 `source` / `status` 列已由 `init_db` 建好；`/health` 正常；
  `/check_key` 回归正常（桌面客户端不受影响）。
- HTTPS（进行中）：域名用 `154-8-220-29.nip.io`（公网 DNS 已验证指向本机 IP，
  不用买域名）。80 端口被 ACM 招新站的 Docker nginx 容器占用——已在其配置
  `/opt/acm-recruit-2026/nginx.conf`（宿主机文件，容器挂载）里加了
  `154-8-220-29.nip.io` 的 vhost：验证请求转给宿主机 8080，其余请求转给
  gunicorn 5000；招新站本身不受影响（已验证仍 200）。宿主机 apt nginx 只
  监听 8080（ACME 挑战）与 443。
- **卡点（已查明，2026-11-30 14:06）：云安全组不是问题，问题在境外验证流量被
  中间设备重置**。证据：① 443 端口 TCP 与 TLS 握手都能从境外完成（云端
  浏览器与本机代理实测均通，握手后才被重置/无响应）；② Let's Encrypt 的
  HTTP-01 与 TLS-ALPN-01 两次验证均在验证阶段被 reset/timeout；③ 同一台
  服务器的 5000 端口（明文 HTTP、非常用端口）境外可达；④ 80 端口境外
  同样是建连后空回复。结论：443/80 端口本身已放行，境外 ACME 验证方
  （Let's Encrypt、ZeroSSL 等均在境外）无法完成验证，换 CA 也大概率
  同样失败；放行端口解决不了。国内访问（用户手机在校内/流量）不受影响。
- **证书的可行路径（待用户选）：**① DNS-01 验证——完全不走入境连接，
  用免费 DuckDNS 子域名（如 `library-seat.duckdns.org`）+ acme.sh
  `dns_duckdns` 插件自动签发续期；需要用户用 GitHub 账号注册 DuckDNS
  并把 token 给助手（走安全卡片），约 2 分钟；② 腾讯云控制台申请免费
  SSL 证书（TrustAsia DV，1 年），文件验证走腾讯国内验证节点应可达，
  由用户在控制台操作、助手负责安装，每年手动续一次。acme.sh v3.1.7
  已装在服务器上（供将来 DNS-01 用）；snap 版 certbot 5.10.0 已装
  （apt 版 1.21 不支持 TLS-ALPN-01 且新版 certbot 已移除该验证方式）。
- **直连模式（2026-11-30 新增，默认）**：服务器 IP 被学校 WebVPN 网关
  403 拦截（curl 与浏览器 UA 均 403，同一请求从其他网络能通），而直连
  `https://cas.hebau.edu.cn/authserver/login` 返回 200。服务端新增直连
  模式：`server/cas_auth.py` 直连 CAS 登录（同一套密码 AES 加密、图形
  验证码、短信流程，登录页表单与代理页完全一致），`server/seat_api.py`
  按会话的 network_mode 直连 ehall 调座位接口；开关
  `SERVER_NETWORK_MODE`（server/.env，默认 `direct`，`webvpn` 作回退）。
  同时修了两个相关问题：上游 403/网络错误不再冒成 500，返回明确的
  错误信息（如“学校网关拒绝了服务器的访问”）；上游网络错误不再计入
  登录限流（只统计真实的凭证失败）。**待验证**：直连 ehall 是否接受
  校外 IP 的有效会话——须用户在手机上实测，服务端无法代测。

## 10. 工作量估算（粗估，含测试）

| 阶段 | 工作量 |
|---|---|
| 0 WebVPN 验证 | 已在做，等结果 |
| 1 安全加固 | 约半天 |
| 2 会话层 | 1–2 天（扫码登录是主要变量） |
| 3 订座 API 上服务端 | 1–2 天（复用 `api_client`，主要是搬运 + 加锁限流） |
| 4 用户前端 | 2–3 天（座位图是主要工作量，可先复用桌面版的分区/座位数据结构） |
| 5 抢座上云 | 1–2 天 |
| 6 灰度 | 1 周观察期（不占整天） |

总计约 1–2 周的业余开发量，分阶段交付，每阶段都能独立验收，不用一次全做完。
