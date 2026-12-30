import json
import os
from datetime import date
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from flask import Flask, flash, g, redirect, render_template, request, url_for
from psycopg2.extras import RealDictCursor

load_dotenv(".env")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-health-log-secret")

STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "json").lower()
DATABASE_URL = os.environ.get("DATABASE_URL", "")

DATA_DIR = Path(__file__).resolve().parent / "data"
SETTINGS_FILE = DATA_DIR / "settings.json"
RECORDS_FILE = DATA_DIR / "records.json"

ALL_METRICS = {
    "bp": {"label": "血圧（最高・最低・脈拍）", "fields": ["systolic", "diastolic", "pulse"]},
    "weight": {"label": "体重 (kg)", "fields": ["weight"]},
    "steps": {"label": "歩数", "fields": ["steps"]},
    "calories": {"label": "カロリー (kcal)", "fields": ["calories"]},
    "memo": {"label": "ひとことメモ", "fields": ["memo"]},
}

DEFAULT_ENABLED = ["bp", "weight", "steps", "memo"]

_db_initialized = False


def use_postgres() -> bool:
    return STORAGE_BACKEND == "postgres" and bool(DATABASE_URL)


def get_conn():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL が設定されていません。")
    if "pg_conn" not in g or g.pg_conn.closed:
        g.pg_conn = psycopg2.connect(DATABASE_URL)
    return g.pg_conn


@app.teardown_appcontext
def close_conn(error=None):
    conn = g.pop("pg_conn", None)
    if conn is not None and not conn.closed:
        conn.close()


def init_db() -> None:
    if not use_postgres():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not SETTINGS_FILE.exists():
            SETTINGS_FILE.write_text(
                json.dumps({"enabled": DEFAULT_ENABLED}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        if not RECORDS_FILE.exists():
            RECORDS_FILE.write_text("[]", encoding="utf-8")
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    enabled_json TEXT NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS records (
                    id SERIAL PRIMARY KEY,
                    measured_at TEXT NOT NULL,
                    systolic TEXT NOT NULL DEFAULT '',
                    diastolic TEXT NOT NULL DEFAULT '',
                    pulse TEXT NOT NULL DEFAULT '',
                    weight TEXT NOT NULL DEFAULT '',
                    steps TEXT NOT NULL DEFAULT '',
                    calories TEXT NOT NULL DEFAULT '',
                    memo TEXT NOT NULL DEFAULT ''
                );
                """
            )
            cur.execute(
                """
                INSERT INTO settings (id, enabled_json)
                VALUES (1, %s)
                ON CONFLICT (id) DO NOTHING;
                """,
                (json.dumps(DEFAULT_ENABLED, ensure_ascii=False),),
            )
        conn.commit()


def ensure_db_initialized() -> None:
    global _db_initialized
    if _db_initialized:
        return
    init_db()
    _db_initialized = True


def get_enabled_metrics() -> list[str]:
    ensure_db_initialized()
    if not use_postgres():
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        loaded = data.get("enabled", DEFAULT_ENABLED)
        enabled = [k for k in loaded if k in ALL_METRICS]
        return enabled or ["bp"]

    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT enabled_json FROM settings WHERE id = 1;")
            row = cur.fetchone()
    if not row:
        return DEFAULT_ENABLED
    loaded = json.loads(row["enabled_json"])
    enabled = [k for k in loaded if k in ALL_METRICS]
    return enabled or ["bp"]


def save_enabled_metrics(enabled: list[str]) -> None:
    ensure_db_initialized()
    clean = [k for k in enabled if k in ALL_METRICS] or ["bp"]
    if not use_postgres():
        SETTINGS_FILE.write_text(
            json.dumps({"enabled": clean}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO settings (id, enabled_json)
                VALUES (1, %s)
                ON CONFLICT (id) DO UPDATE SET enabled_json = EXCLUDED.enabled_json;
                """,
                (json.dumps(clean, ensure_ascii=False),),
            )
        conn.commit()


def get_records() -> list[dict]:
    ensure_db_initialized()
    if not use_postgres():
        rows = json.loads(RECORDS_FILE.read_text(encoding="utf-8"))
        return sorted(rows, key=lambda r: (r.get("measured_at", ""), r.get("id", 0)), reverse=True)

    with get_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, measured_at, systolic, diastolic, pulse, weight, steps, calories, memo
                FROM records
                ORDER BY measured_at DESC, id DESC;
                """
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def get_record_by_id(record_id: int) -> dict | None:
    for r in get_records():
        if int(r["id"]) == int(record_id):
            return r
    return None


def insert_record(entry: dict) -> None:
    ensure_db_initialized()
    if not use_postgres():
        rows = json.loads(RECORDS_FILE.read_text(encoding="utf-8"))
        next_id = max([int(r.get("id", 0)) for r in rows], default=0) + 1
        row = {"id": next_id, **entry}
        rows.append(row)
        RECORDS_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO records (measured_at, systolic, diastolic, pulse, weight, steps, calories, memo)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    entry["measured_at"],
                    entry["systolic"],
                    entry["diastolic"],
                    entry["pulse"],
                    entry["weight"],
                    entry["steps"],
                    entry["calories"],
                    entry["memo"],
                ),
            )
        conn.commit()


def update_record(record_id: int, entry: dict) -> None:
    ensure_db_initialized()
    if not use_postgres():
        rows = json.loads(RECORDS_FILE.read_text(encoding="utf-8"))
        for i, r in enumerate(rows):
            if int(r.get("id", 0)) == int(record_id):
                rows[i] = {"id": record_id, **entry}
                break
        RECORDS_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE records
                SET measured_at = %s,
                    systolic = %s,
                    diastolic = %s,
                    pulse = %s,
                    weight = %s,
                    steps = %s,
                    calories = %s,
                    memo = %s
                WHERE id = %s;
                """,
                (
                    entry["measured_at"],
                    entry["systolic"],
                    entry["diastolic"],
                    entry["pulse"],
                    entry["weight"],
                    entry["steps"],
                    entry["calories"],
                    entry["memo"],
                    record_id,
                ),
            )
        conn.commit()


def delete_record_by_id(record_id: int) -> None:
    ensure_db_initialized()
    if not use_postgres():
        rows = json.loads(RECORDS_FILE.read_text(encoding="utf-8"))
        rows = [r for r in rows if int(r.get("id", 0)) != int(record_id)]
        RECORDS_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM records WHERE id = %s;", (record_id,))
        conn.commit()


def parse_form_fields(form, enabled: list[str]) -> dict:
    entry = {
        "measured_at": form.get("measured_at") or str(date.today()),
        "systolic": "",
        "diastolic": "",
        "pulse": "",
        "weight": "",
        "steps": "",
        "calories": "",
        "memo": "",
    }
    if "bp" in enabled:
        entry["systolic"] = form.get("systolic", "")
        entry["diastolic"] = form.get("diastolic", "")
        entry["pulse"] = form.get("pulse", "")
    if "weight" in enabled:
        entry["weight"] = form.get("weight", "")
    if "steps" in enabled:
        entry["steps"] = form.get("steps", "")
    if "calories" in enabled:
        entry["calories"] = form.get("calories", "")
    if "memo" in enabled:
        entry["memo"] = form.get("memo", "")
    return entry


def build_chart_data(records: list[dict]) -> dict:
    ordered = sorted(records, key=lambda r: (r.get("measured_at", ""), r.get("id", 0)))
    labels = []
    weights = []
    systolics = []
    diastolics = []

    for r in ordered:
        labels.append(r.get("measured_at", ""))

        w_raw = str(r.get("weight", "")).strip()
        try:
            weights.append(float(w_raw) if w_raw != "" else None)
        except ValueError:
            weights.append(None)

        s_raw = str(r.get("systolic", "")).strip()
        try:
            systolics.append(int(s_raw) if s_raw != "" else None)
        except ValueError:
            systolics.append(None)

        d_raw = str(r.get("diastolic", "")).strip()
        try:
            diastolics.append(int(d_raw) if d_raw != "" else None)
        except ValueError:
            diastolics.append(None)

    return {
        "labels": labels,
        "weights": weights,
        "systolics": systolics,
        "diastolics": diastolics,
    }


@app.route("/", methods=["GET", "POST"])
def index():
    enabled = get_enabled_metrics()
    records = get_records()

    if request.method == "POST":
        entry = parse_form_fields(request.form, enabled)
        if any(r["measured_at"] == entry["measured_at"] for r in records):
            flash(f"{entry['measured_at']} の記録はすでに存在します（重複登録に注意）。", "warning")

        if "weight" in enabled and not str(entry.get("weight", "")).strip():
            flash("体重が入力されていません（未入力のまま登録しました）。", "info")

        insert_record(entry)
        flash("記録を追加しました。", "success")
        return redirect(url_for("index"))

    chart_records = sorted(records, key=lambda r: (r.get("measured_at", ""), r.get("id", 0)))
    chart_data = build_chart_data(records)

    seen_dates = set()
    dup_set = []
    for r in records:
        d = r.get("measured_at", "")
        if d in seen_dates and d not in dup_set:
            dup_set.append(d)
        seen_dates.add(d)

    return render_template(
        "index.html",
        all_metrics=ALL_METRICS,
        enabled=enabled,
        records=records,
        chart_records=chart_records,
        chart_data=chart_data,
        duplicate_dates=dup_set,
        today=str(date.today()),
        backend="postgres" if use_postgres() else "json",
    )


@app.route("/setup", methods=["GET", "POST"])
def setup():
    enabled = get_enabled_metrics()
    if request.method == "POST":
        selected = request.form.getlist("metrics")
        save_enabled_metrics(selected)
        flash("表示項目を更新しました。", "success")
        return redirect(url_for("index"))

    return render_template(
        "setup.html",
        metrics=ALL_METRICS,
        all_metrics=ALL_METRICS,
        enabled=enabled,
    )


@app.route("/records/<int:record_id>/edit", methods=["GET", "POST"])
def edit_record(record_id: int):
    record = get_record_by_id(record_id)
    if not record:
        flash("対象の記録が見つかりません。", "warning")
        return redirect(url_for("index"))

    enabled = get_enabled_metrics()
    if request.method == "POST":
        entry = parse_form_fields(request.form, enabled)
        update_record(record_id, entry)
        flash("記録を更新しました。", "success")
        return redirect(url_for("index"))

    return render_template("edit.html", record=record, all_metrics=ALL_METRICS, enabled=enabled)


@app.route("/records/<int:record_id>/delete", methods=["POST"])
def delete_record(record_id: int):
    delete_record_by_id(record_id)
    flash("記録を削除しました。", "info")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)
