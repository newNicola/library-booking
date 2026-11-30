-- Web 端迁移阶段 2：用户会话与活动日志（只做加法，不动旧表旧数据）
-- 已部署的库：mysql -u library_app -p library_seat < server/migrations/002_web_sessions.sql
-- 新安装：server/db.py 的 init_db() 会直接建好这些表与列，不需要手动执行本文件。

CREATE TABLE IF NOT EXISTS user_sessions (
  user_id      VARCHAR(64)  NOT NULL PRIMARY KEY,
  enc_cookies  TEXT         NOT NULL,
  webvpn_token VARCHAR(128) NULL,
  network_mode VARCHAR(16)  NOT NULL DEFAULT 'webvpn',
  expires_at   DATETIME     NULL,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                         ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_activities (
  id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  user_id    VARCHAR(64)  NULL,
  action     VARCHAR(32)  NOT NULL,
  detail     VARCHAR(512) NULL,
  source     VARCHAR(16)  NOT NULL DEFAULT 'web',
  KEY idx_user_created (user_id, created_at),
  KEY idx_action_created (action, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- bookings 表：区分桌面版与 Web 端的上报（灰度期对照用）
ALTER TABLE bookings ADD COLUMN source VARCHAR(16) NOT NULL DEFAULT 'desktop';
ALTER TABLE bookings ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'ok';
