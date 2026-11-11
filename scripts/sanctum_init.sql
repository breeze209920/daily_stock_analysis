-- ==========================================================
-- 静研堂 (Sanctum) 建表脚本 — SQLite 方言
-- 来源: stock_analysis.db 真实 .schema 导出（已去冗余单列索引）
-- ==========================================================

PRAGMA foreign_keys = ON;

-- Idempotent: drop before create
BEGIN;
DROP TABLE IF EXISTS "sanctum_compliance_logs";
DROP TABLE IF EXISTS "sanctum_messages";
DROP TABLE IF EXISTS "sanctum_online_presence";
DROP TABLE IF EXISTS "sanctum_review_logs";
DROP TABLE IF EXISTS "sanctum_stock_notes";
DROP TABLE IF EXISTS "sanctum_holdings";
DROP TABLE IF EXISTS "sanctum_user_workspace";
DROP TABLE IF EXISTS "sanctum_reservations";
DROP TABLE IF EXISTS "sanctum_seats";
COMMIT;

-- ----------------------------------------------------------
-- sanctum_seats
--   静研堂座位/工位 — 禅静区 / 自习区 / 研讨舱 / 缓冲服务区
-- ----------------------------------------------------------
CREATE TABLE sanctum_seats (
	id INTEGER NOT NULL, 
	seat_code VARCHAR(32) NOT NULL, 
	zone VARCHAR(32) NOT NULL, 
	capacity INTEGER NOT NULL, 
	amenities TEXT, 
	status VARCHAR(16) NOT NULL, 
	hourly_rate FLOAT, 
	description TEXT, 
	created_at DATETIME, 
	updated_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_sanctum_seats_seat_code ON sanctum_seats (seat_code);
CREATE INDEX ix_sanctum_seats_zone_status ON sanctum_seats (zone, status);

-- ----------------------------------------------------------
-- sanctum_reservations
--   座位预约 — 含签到签出、金额、状态流转
-- ----------------------------------------------------------
CREATE TABLE sanctum_reservations (
	id INTEGER NOT NULL, 
	seat_id INTEGER NOT NULL, 
	seat_code VARCHAR(32) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	user_name VARCHAR(128), 
	start_time DATETIME NOT NULL, 
	end_time DATETIME NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	check_in_at DATETIME, 
	check_out_at DATETIME, 
	total_amount FLOAT, 
	notes TEXT, 
	created_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(seat_id) REFERENCES sanctum_seats (id)
);
CREATE INDEX ix_sanctum_reservations_end_time ON sanctum_reservations (end_time);
CREATE INDEX ix_sanctum_reservations_seat_code ON sanctum_reservations (seat_code);
CREATE INDEX ix_sanctum_reservations_seat_time ON sanctum_reservations (seat_id, start_time, status);
CREATE INDEX ix_sanctum_reservations_start_time ON sanctum_reservations (start_time);
CREATE INDEX ix_sanctum_reservations_user ON sanctum_reservations (user_id, start_time);

-- ----------------------------------------------------------
-- sanctum_user_workspace
--   投研工作台自选股池 — 按分组管理，UNIQUE(user_id, group_name, code)
-- ----------------------------------------------------------
CREATE TABLE sanctum_user_workspace (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	group_name VARCHAR(64) NOT NULL, 
	code VARCHAR(10) NOT NULL, 
	name VARCHAR(50), 
	market VARCHAR(10), 
	tags VARCHAR(255), 
	priority INTEGER, 
	notes TEXT, 
	source VARCHAR(32), 
	created_at DATETIME, 
	updated_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uix_sanctum_workspace_user_group_code UNIQUE (user_id, group_name, code)
);
CREATE INDEX ix_sanctum_user_workspace_code ON sanctum_user_workspace (code);
CREATE INDEX ix_sanctum_user_workspace_group_name ON sanctum_user_workspace (group_name);
CREATE INDEX ix_sanctum_user_workspace_user_id ON sanctum_user_workspace (user_id);

-- ----------------------------------------------------------
-- sanctum_holdings
--   持仓索引 — 仅存存在性+个股关联+标签，不存成本/盈亏明文
-- ----------------------------------------------------------
CREATE TABLE sanctum_holdings (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	code VARCHAR(10) NOT NULL, 
	name VARCHAR(50), 
	market VARCHAR(10), 
	notes TEXT, 
	tags VARCHAR(255), 
	created_at DATETIME, 
	updated_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uix_sanctum_holdings_user_code UNIQUE (user_id, code)
);
CREATE INDEX ix_sanctum_holdings_code ON sanctum_holdings (code);
CREATE INDEX ix_sanctum_holdings_user_id ON sanctum_holdings (user_id);

-- ----------------------------------------------------------
-- sanctum_stock_notes
--   研报笔记 — 研报摘要/财报阅读/K线推演/基本面要点/图片引用
-- ----------------------------------------------------------
CREATE TABLE sanctum_stock_notes (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	code VARCHAR(10) NOT NULL, 
	name VARCHAR(50), 
	title VARCHAR(200) NOT NULL, 
	category VARCHAR(32), 
	content TEXT NOT NULL, 
	image_refs TEXT, 
	tags VARCHAR(255), 
	created_at DATETIME, 
	updated_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_sanctum_stock_notes_code ON sanctum_stock_notes (code);
CREATE INDEX ix_sanctum_stock_notes_created ON sanctum_stock_notes (user_id, created_at);
CREATE INDEX ix_sanctum_stock_notes_created_at ON sanctum_stock_notes (created_at);
CREATE INDEX ix_sanctum_stock_notes_user_code ON sanctum_stock_notes (user_id, code);

-- ----------------------------------------------------------
-- sanctum_review_logs
--   复盘日志 — 每日唯一(user_id+log_date)，含禅静式 mood + gratitude
-- ----------------------------------------------------------
CREATE TABLE sanctum_review_logs (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	log_date DATE NOT NULL, 
	mood VARCHAR(16), 
	market_observation TEXT, 
	trades_summary TEXT, 
	lessons TEXT, 
	gratitude TEXT, 
	stocks_focused TEXT, 
	created_at DATETIME, 
	updated_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uix_sanctum_review_user_date UNIQUE (user_id, log_date)
);
CREATE INDEX ix_sanctum_review_logs_log_date ON sanctum_review_logs (log_date);
CREATE INDEX ix_sanctum_review_logs_user_id ON sanctum_review_logs (user_id);

-- ----------------------------------------------------------
-- sanctum_online_presence
--   在线心跳 — TTL 120s；allow_contact 控制私聊开关；user_id UNIQUE
-- ----------------------------------------------------------
CREATE TABLE sanctum_online_presence (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	user_name VARCHAR(128), 
	avatar VARCHAR(255), 
	zone VARCHAR(32), 
	allow_contact BOOLEAN NOT NULL, 
	status_message VARCHAR(255), 
	last_heartbeat DATETIME, 
	joined_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_sanctum_online_presence_last_heartbeat ON sanctum_online_presence (last_heartbeat);
CREATE UNIQUE INDEX ix_sanctum_online_presence_user_id ON sanctum_online_presence (user_id);

-- ----------------------------------------------------------
-- sanctum_messages
--   站内消息 — session_id 私聊双方哈希归一；risk_check pass/warn/block
-- ----------------------------------------------------------
CREATE TABLE sanctum_messages (
	id INTEGER NOT NULL, 
	sender_id VARCHAR(64) NOT NULL, 
	sender_name VARCHAR(128), 
	receiver_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64), 
	content TEXT NOT NULL, 
	msg_type VARCHAR(16) NOT NULL, 
	seat_booth_code VARCHAR(32), 
	risk_check VARCHAR(16), 
	created_at DATETIME, 
	is_read BOOLEAN, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_sanctum_messages_created_at ON sanctum_messages (created_at);
CREATE INDEX ix_sanctum_messages_receiver_unread ON sanctum_messages (receiver_id, is_read);
CREATE INDEX ix_sanctum_messages_sender_id ON sanctum_messages (sender_id);
CREATE INDEX ix_sanctum_messages_session ON sanctum_messages (session_id, created_at);

-- ----------------------------------------------------------
-- sanctum_compliance_logs
--   风控合规日志 — 消息扫描命中、研讨舱巡查、违规处置
-- ----------------------------------------------------------
CREATE TABLE sanctum_compliance_logs (
	id INTEGER NOT NULL, 
	user_id VARCHAR(64), 
	actor_id VARCHAR(64), 
	action VARCHAR(32) NOT NULL, 
	target VARCHAR(128), 
	reason TEXT, 
	evidence TEXT, 
	created_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_sanctum_compliance_logs_action ON sanctum_compliance_logs (action);
CREATE INDEX ix_sanctum_compliance_logs_actor_id ON sanctum_compliance_logs (actor_id);
CREATE INDEX ix_sanctum_compliance_logs_created_at ON sanctum_compliance_logs (created_at);
CREATE INDEX ix_sanctum_compliance_logs_user_id ON sanctum_compliance_logs (user_id);

-- ==========================================================
-- 初始种子数据 — 静研堂 MVP 标准配置
-- ==========================================================
INSERT OR IGNORE INTO sanctum_seats (seat_code, zone, capacity, status, hourly_rate, description) VALUES
  -- 禅静区：最高安静等级，一人一舱
  ('ZEN-001', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #01'),
  ('ZEN-002', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #02'),
  ('ZEN-003', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #03'),
  ('ZEN-004', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #04'),
  ('ZEN-005', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #05'),
  ('ZEN-006', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #06'),
  ('ZEN-007', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #07'),
  ('ZEN-008', 'zen',    1, 'active', 20.00, '禅静区 - 单人舱 #08'),
  -- 自习区：咖啡厅式低噪安静
  ('STU-001', 'study',  1, 'active', 12.00, '自习区 #01'),
  ('STU-002', 'study',  1, 'active', 12.00, '自习区 #02'),
  ('STU-003', 'study',  1, 'active', 12.00, '自习区 #03'),
  ('STU-004', 'study',  1, 'active', 12.00, '自习区 #04'),
  ('STU-005', 'study',  1, 'active', 12.00, '自习区 #05'),
  ('STU-006', 'study',  1, 'active', 12.00, '自习区 #06'),
  -- 研讨舱：可预约独立讨论
  ('BOOTH-201', 'booth', 2, 'active', 30.00, '研讨舱 #201 (2人) - 投屏+白板'),
  ('BOOTH-401', 'booth', 4, 'active', 50.00, '研讨舱 #401 (4人) - 投屏+白板'),
  ('BOOTH-402', 'booth', 4, 'active', 50.00, '研讨舱 #402 (4人) - 投屏+白板'),
  -- 缓冲服务区
  ('LOUNGE-001','lounge',1, 'active',  0.00, '缓冲区 - 免费临时休息');

INSERT OR IGNORE INTO sanctum_user_workspace (user_id, group_name, code, name, notes, source) VALUES
  -- 示例：系统管理员的自选池（真实部署后由用户自己维护）
  ('system', '默认池', '600519', '贵州茅台', '消费龙头', 'demo'),
  ('system', '默认池', 'AAPL',   'Apple',    '科技龙头', 'demo'),
  ('system', '观察仓', '300750', '宁德时代', '新能源跟踪', 'demo');
