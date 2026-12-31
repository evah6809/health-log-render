CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE records ADD COLUMN IF NOT EXISTS user_id INTEGER;


-- postgresql://health_log_db_9qd8_user:V4iZDHAef2QfFa66zNw1NgHYREI5M9A9@dpg-dcq8ge942hec73asvfr0-a.oregon-postgres.render.com/health_log_db_9qd8