"""
Unified Cross-Dashboard Observability Chat Assistant

Reads all persona Grafana dashboard JSONs, selects relevant PromQL/LogQL queries
based on the user's natural-language prompt (across ANY dashboard), fetches live
telemetry from Prometheus & Loki, and returns a concise, data-backed answer.
"""

import glob
import json
import os
import re
import time

import requests
from flask import Flask, jsonify, render_template_string, request

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

DASHBOARDS_DIR = os.getenv("DASHBOARDS_DIR", "/dashboards")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
LOKI_URL = os.getenv("LOKI_URL", "http://loki:3100")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "").strip() or None
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

app = Flask(__name__)


def get_llm_client():
    if not OPENAI_API_KEY or OpenAI is None:
        return None
    kwargs = {"api_key": OPENAI_API_KEY}
    if OPENAI_BASE_URL:
        kwargs["base_url"] = OPENAI_BASE_URL
    return OpenAI(**kwargs)


def load_dashboard_catalog():
    """Parse all Grafana dashboard JSONs into a flat list of queryable panels."""
    catalog = []
    for path in sorted(glob.glob(os.path.join(DASHBOARDS_DIR, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as f:
                dash = json.load(f)
        except Exception:
            continue
        dash_title = dash.get("title", os.path.basename(path))
        dash_uid = dash.get("uid", "")
        for panel in dash.get("panels", []):
            ptype = panel.get("type", "")
            if ptype in ("row", "text"):
                continue
            targets = panel.get("targets", [])
            if not targets:
                continue
            ds_type = panel.get("datasource", {}).get("type", "prometheus")
            exprs = [t.get("expr", "") for t in targets if t.get("expr")]
            if not exprs:
                continue
            catalog.append(
                {
                    "id": len(catalog),
                    "dashboard": dash_title,
                    "dashboard_uid": dash_uid,
                    "panel_title": panel.get("title", "Untitled"),
                    "datasource": ds_type,
                    "exprs": exprs,
                    "unit": panel.get("fieldConfig", {}).get("defaults", {}).get("unit", ""),
                }
            )
    return catalog


def normalize_query(expr):
    """Replace Grafana template variables ($namespace, $agent, $team, $level) with '.*'."""
    return re.sub(r"\$(?:namespace|agent|team|level)\b", ".*", expr)


def select_panels_keyword(question, catalog, top_k=4):
    """Fallback keyword matcher when no LLM API key is configured."""
    tokens = set(re.findall(r"[a-z0-9]+", question.lower()))
    synonyms = {
        "cpu": {"cpu", "pod", "pods", "infra", "memory"},
        "memory": {"memory", "mem", "pod", "infra"},
        "pod": {"pod", "pods", "healthy", "degraded", "restarts", "namespace"},
        "error": {"error", "5xx", "failure", "failed", "incidents", "logs"},
        "latency": {"latency", "slow", "p95", "p50", "duration", "llm", "tool"},
        "cost": {"cost", "usd", "spend", "price", "money", "budget"},
        "token": {"token", "tokens", "prompt", "completion"},
        "sla": {"sla", "compliance", "availability", "reliability"},
        "user": {"user", "users", "active", "adoption", "feedback", "rating", "sentiment"},
        "agent": {"agent", "agents", "execution", "executions", "retries", "completion"},
        "log": {"log", "logs", "trace"},
    }
    expanded = set(tokens)
    for t in tokens:
        if t in synonyms:
            expanded |= synonyms[t]

    scored = []
    for item in catalog:
        haystack = f"{item['dashboard']} {item['panel_title']} {' '.join(item['exprs'])}".lower()
        hay_tokens = set(re.findall(r"[a-z0-9_]+", haystack))
        score = sum(2 if t in item["panel_title"].lower() else 1 for t in expanded if any(t in h for h in hay_tokens))
        if score > 0:
            scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return catalog[:top_k]
    return [x[1] for x in scored[:top_k]]


def select_panels_llm(client, question, catalog):
    """Use LLM to pick the most relevant panels across all dashboards."""
    summary_lines = [
        f"[{p['id']}] Dashboard: {p['dashboard']} | Panel: {p['panel_title']} ({p['datasource']})"
        for p in catalog
    ]
    prompt = (
        "You are an observability router. Given a user question and a list of Grafana dashboard panels "
        "across DevOps, Platform/SRE, Product Management, and Engineering Leadership dashboards, "
        "select 1 to 4 panel IDs that best answer the question (even if they come from different dashboards).\n\n"
        f"Panels:\n" + "\n".join(summary_lines) + "\n\n"
        f"Question: {question}\n\n"
        'Respond ONLY with valid JSON: {"panel_ids": [0, 1]}'
    )
    resp = client.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    text = resp.choices[0].message.content.strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    data = json.loads(match.group(0) if match else text)
    ids = [i for i in data.get("panel_ids", []) if isinstance(i, int) and 0 <= i < len(catalog)]
    return [catalog[i] for i in ids[:4]] if ids else select_panels_keyword(question, catalog)


def query_prometheus(expr):
    clean = normalize_query(expr)
    r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": clean}, timeout=5)
    r.raise_for_status()
    payload = r.json()
    results = payload.get("data", {}).get("result", [])
    formatted = []
    for item in results[:10]:
        metric = item.get("metric", {})
        val = item.get("value", [None, None])[1]
        try:
            num = round(float(val), 4)
        except (TypeError, ValueError):
            num = val
        label_str = ", ".join(f"{k}={v}" for k, v in metric.items() if k != "__name__")
        formatted.append({"labels": label_str or "total", "value": num})
    return {"query": clean, "results": formatted}


def query_loki(expr):
    clean = normalize_query(expr)
    now_ns = int(time.time() * 1e9)
    start_ns = now_ns - int(15 * 60 * 1e9)
    r = requests.get(
        f"{LOKI_URL}/loki/api/v1/query_range",
        params={"query": clean, "start": start_ns, "end": now_ns, "limit": 8},
        timeout=5,
    )
    r.raise_for_status()
    streams = r.json().get("data", {}).get("result", [])
    lines = []
    for s in streams:
        for _, line in s.get("values", []):
            lines.append(line)
    return {"query": clean, "results": lines[:8]}


def fetch_panel_data(selected_panels):
    fetched = []
    for p in selected_panels:
        panel_data = {
            "dashboard": p["dashboard"],
            "panel": p["panel_title"],
            "datasource": p["datasource"],
            "unit": p["unit"],
            "queries": [],
        }
        for expr in p["exprs"]:
            try:
                if p["datasource"] == "loki":
                    panel_data["queries"].append(query_loki(expr))
                else:
                    panel_data["queries"].append(query_prometheus(expr))
            except Exception as exc:
                panel_data["queries"].append({"query": expr, "error": str(exc)})
        fetched.append(panel_data)
    return fetched


def strip_markdown(text):
    """Ensure output is clean plain text without **, __, #, or backticks."""
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = text.replace("**", "").replace("__", "")
    return text.strip()


def synthesize_answer(client, question, fetched_data):
    if client:
        prompt = (
            "You are an AI Observability Assistant. Answer the user's question concisely using ONLY the live "
            "metrics and logs fetched from the Grafana dashboards below. Mention the exact numbers and which "
            "dashboard(s) they came from. If an anomaly, high error rate, latency spike, or cost issue is visible, "
            "highlight it clearly.\n"
            "IMPORTANT FORMATTING RULE: Respond in clean, natural plain text only. "
            "Do NOT use markdown formatting like **, *, #, _, or backticks (`).\n\n"
            f"Question: {question}\n\n"
            f"Live Telemetry:\n{json.dumps(fetched_data, indent=2)}"
        )
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
        )
        return strip_markdown(resp.choices[0].message.content)

    # Clean plain-text fallback when no OPENAI_API_KEY is set
    lines = ["Live metrics pulled from your Grafana dashboards:"]
    for item in fetched_data:
        lines.append(f"\n{item['panel']} ({item['dashboard']}):")
        for q in item["queries"]:
            if "error" in q:
                lines.append(f"  - Error querying: {q['error']}")
            elif not q["results"]:
                lines.append("  - No data returned yet")
            elif item["datasource"] == "loki":
                for log_line in q["results"][:3]:
                    lines.append(f"  - {log_line[:140]}")
            else:
                for res in q["results"][:6]:
                    unit_str = f" {item['unit']}" if item["unit"] else ""
                    lines.append(f"  - {res['labels']}: {res['value']}{unit_str}")
    return "\n".join(lines)


HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Observability AI Assistant</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: #212121;
      color: #ececec;
      display: flex;
      height: 100vh;
      overflow: hidden;
    }
    /* Sidebar */
    .sidebar {
      width: 260px;
      background: #171717;
      border-right: 1px solid #2b2b2b;
      display: flex;
      flex-direction: column;
      padding: 12px;
      flex-shrink: 0;
    }
    .new-chat-btn {
      display: flex;
      align-items: center;
      gap: 10px;
      width: 100%;
      padding: 10px 12px;
      border-radius: 8px;
      border: 1px solid #333;
      background: transparent;
      color: #ececec;
      font-size: 14px;
      font-weight: 500;
      cursor: pointer;
      transition: background 0.15s;
    }
    .new-chat-btn:hover { background: #262626; }
    .sidebar-section {
      margin-top: 20px;
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: #8e8e8e;
      padding: 0 8px 8px;
    }
    .side-prompt {
      text-align: left;
      width: 100%;
      background: transparent;
      border: none;
      color: #cfcfcf;
      padding: 8px 10px;
      border-radius: 8px;
      font-size: 13px;
      cursor: pointer;
      line-height: 1.35;
      margin-bottom: 2px;
      transition: background 0.15s;
    }
    .side-prompt:hover { background: #262626; color: #fff; }
    .sidebar-footer {
      margin-top: auto;
      padding-top: 12px;
      border-top: 1px solid #2b2b2b;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .grafana-link {
      display: block;
      text-decoration: none;
      color: #cfcfcf;
      font-size: 13px;
      padding: 8px 10px;
      border-radius: 8px;
      background: #222;
      text-align: center;
      border: 1px solid #333;
    }
    .grafana-link:hover { background: #2c2c2c; color: #fff; }
    .status-pill {
      font-size: 12px;
      padding: 6px 10px;
      border-radius: 8px;
      background: #242933;
      color: #8ab8ff;
      text-align: center;
    }
    .status-pill.live { background: #183022; color: #73bf69; }

    /* Main Area */
    .main {
      flex: 1;
      display: flex;
      flex-direction: column;
      height: 100vh;
      position: relative;
    }
    .topbar {
      height: 54px;
      padding: 0 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid #2b2b2b;
      flex-shrink: 0;
    }
    .topbar-title { font-size: 15px; font-weight: 600; color: #ececec; }
    .topbar-sub { font-size: 12px; color: #9a9a9a; }

    .chat-scroll {
      flex: 1;
      overflow-y: auto;
      padding: 24px 16px 140px;
    }
    .chat-container {
      max-width: 760px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 24px;
    }

    /* Empty Welcome State */
    .welcome {
      margin: 6vh auto 0;
      max-width: 720px;
      text-align: center;
    }
    .welcome h2 { font-size: 26px; font-weight: 600; margin: 0 0 8px; color: #fff; }
    .welcome p { font-size: 14px; color: #a0a0a0; margin: 0 0 28px; }
    .cards {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
      text-align: left;
    }
    .card {
      background: #2a2a2a;
      border: 1px solid #383838;
      border-radius: 12px;
      padding: 14px 16px;
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s;
    }
    .card:hover { background: #323232; border-color: #555; }
    .card-tag { font-size: 11px; font-weight: 600; color: #8ab8ff; text-transform: uppercase; margin-bottom: 6px; }
    .card-text { font-size: 13px; color: #e2e2e2; line-height: 1.4; }

    /* Messages */
    .msg-row { display: flex; gap: 14px; align-items: flex-start; }
    .msg-row.user-row { justify-content: flex-end; }
    .avatar {
      width: 32px;
      height: 32px;
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 13px;
      font-weight: 600;
      flex-shrink: 0;
      background: #10a37f;
      color: #fff;
    }
    .user-bubble {
      max-width: 75%;
      background: #2f2f2f;
      color: #f4f4f4;
      padding: 12px 18px;
      border-radius: 18px;
      font-size: 15px;
      line-height: 1.55;
      white-space: pre-wrap;
    }
    .bot-content {
      flex: 1;
      min-width: 0;
      font-size: 15px;
      line-height: 1.65;
      color: #ececec;
      white-space: pre-wrap;
      padding-top: 3px;
    }
    .sources {
      margin-top: 12px;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .sources-label { font-size: 12px; color: #8e8e8e; margin-right: 4px; }
    .pill {
      font-size: 12px;
      background: #2a2f3a;
      color: #9ec2ff;
      border: 1px solid #394254;
      padding: 3px 10px;
      border-radius: 999px;
    }
    .thinking { color: #9a9a9a; font-style: italic; }

    /* Bottom Composer */
    .composer-wrap {
      position: absolute;
      bottom: 0;
      left: 0;
      right: 0;
      padding: 12px 16px 20px;
      background: linear-gradient(to top, #212121 75%, rgba(33,33,33,0));
    }
    .composer {
      max-width: 760px;
      margin: 0 auto;
      background: #2f2f2f;
      border: 1px solid #3f3f3f;
      border-radius: 24px;
      padding: 10px 12px 10px 18px;
      display: flex;
      align-items: flex-end;
      gap: 10px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.25);
    }
    .composer textarea {
      flex: 1;
      background: transparent;
      border: none;
      color: #fff;
      font-family: inherit;
      font-size: 15px;
      line-height: 1.45;
      resize: none;
      max-height: 160px;
      outline: none;
      padding: 4px 0;
    }
    .send-btn {
      width: 34px;
      height: 34px;
      border-radius: 50%;
      border: none;
      background: #fff;
      color: #111;
      font-size: 16px;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      transition: opacity 0.15s;
    }
    .send-btn:hover { opacity: 0.85; }
    @media (max-width: 768px) {
      .sidebar { display: none; }
      .cards { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <aside class="sidebar">
    <button class="new-chat-btn" onclick="resetChat()">+ New chat</button>
    <div class="sidebar-section">Quick Persona Queries</div>
    <button class="side-prompt" onclick="ask(this.innerText)">Are any pods degraded and what is the current CPU usage?</button>
    <button class="side-prompt" onclick="ask(this.innerText)">Which agent has the highest latency or failure rate right now?</button>
    <button class="side-prompt" onclick="ask(this.innerText)">How are user feedback ratings and task completion rates?</button>
    <button class="side-prompt" onclick="ask(this.innerText)">What is our SLA compliance, token usage, and inference cost?</button>
    <button class="side-prompt" onclick="ask(this.innerText)">Give me an overall health check across all dashboards.</button>

    <div class="sidebar-footer">
      <a class="grafana-link" href="http://localhost:3000" target="_blank">Open Grafana Dashboards</a>
      <div class="status-pill {{ 'live' if llm_enabled else '' }}">
        {{ 'Connected: ' + model if llm_enabled else 'Local Metric Mode' }}
      </div>
    </div>
  </aside>

  <main class="main">
    <div class="topbar">
      <div class="topbar-title">Observability AI Assistant</div>
      <div class="topbar-sub">Cross-Dashboard Metrics &amp; Logs</div>
    </div>

    <div class="chat-scroll" id="chatScroll">
      <div class="chat-container" id="chat">
        <div class="welcome" id="welcome">
          <h2>What would you like to inspect?</h2>
          <p>Ask any question in plain English. I automatically pull live metrics and logs from DevOps, SRE, Product, and Leadership dashboards.</p>
          <div class="cards">
            <div class="card" onclick="ask('Are any pods degraded and what is the current CPU and memory usage?')">
              <div class="card-tag">DevOps</div>
              <div class="card-text">Are any pods degraded and what is the current CPU and memory usage?</div>
            </div>
            <div class="card" onclick="ask('Which agent has the highest latency or failure rate right now?')">
              <div class="card-tag">Platform / SRE</div>
              <div class="card-text">Which agent has the highest latency or failure rate right now?</div>
            </div>
            <div class="card" onclick="ask('How are user feedback ratings, active users, and task completion rates?')">
              <div class="card-tag">Product Managers</div>
              <div class="card-text">How are user feedback ratings, active users, and task completion rates?</div>
            </div>
            <div class="card" onclick="ask('What is our current SLA compliance, token usage, and inference cost?')">
              <div class="card-tag">Leadership</div>
              <div class="card-text">What is our current SLA compliance, token usage, and inference cost?</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="composer-wrap">
      <form class="composer" onsubmit="event.preventDefault(); sendFromInput();">
        <textarea id="q" rows="1" placeholder="Message Observability AI..." oninput="autoResize(this)" onkeydown="handleKey(event)"></textarea>
        <button class="send-btn" type="submit" title="Send">&#8593;</button>
      </form>
    </div>
  </main>

  <script>
    const chat = document.getElementById('chat');
    const chatScroll = document.getElementById('chatScroll');
    const input = document.getElementById('q');
    const welcomeHTML = document.getElementById('welcome').outerHTML;

    function autoResize(el) {
      el.style.height = 'auto';
      el.style.height = Math.min(el.scrollHeight, 160) + 'px';
    }

    function handleKey(e) {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendFromInput();
      }
    }

    function sendFromInput() {
      const text = input.value.trim();
      if (!text) return;
      input.value = '';
      input.style.height = 'auto';
      ask(text);
    }

    function resetChat() {
      chat.innerHTML = welcomeHTML;
    }

    async function ask(text) {
      const w = document.getElementById('welcome');
      if (w) w.remove();

      addUserMsg(text);
      const loadingRow = addBotMsg('Thinking and querying live dashboards...', [], true);

      try {
        const res = await fetch('/api/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ question: text })
        });
        const data = await res.json();
        loadingRow.remove();
        addBotMsg(data.answer || data.error || 'No response received.', data.sources || [], false);
      } catch (e) {
        loadingRow.remove();
        addBotMsg('Error contacting assistant backend: ' + e, [], false);
      }
    }

    function addUserMsg(text) {
      const row = document.createElement('div');
      row.className = 'msg-row user-row';
      const bubble = document.createElement('div');
      bubble.className = 'user-bubble';
      bubble.innerText = text;
      row.appendChild(bubble);
      chat.appendChild(row);
      chatScroll.scrollTop = chatScroll.scrollHeight;
    }

    function addBotMsg(text, sources = [], isLoading = false) {
      const row = document.createElement('div');
      row.className = 'msg-row';

      const avatar = document.createElement('div');
      avatar.className = 'avatar';
      avatar.innerText = 'AI';

      const content = document.createElement('div');
      content.className = 'bot-content' + (isLoading ? ' thinking' : '');
      content.innerText = text;

      if (sources.length) {
        const srcWrap = document.createElement('div');
        srcWrap.className = 'sources';
        const lbl = document.createElement('span');
        lbl.className = 'sources-label';
        lbl.innerText = 'Sources:';
        srcWrap.appendChild(lbl);
        sources.forEach(x => {
          const pill = document.createElement('span');
          pill.className = 'pill';
          pill.innerText = `${x.dashboard} -> ${x.panel}`;
          srcWrap.appendChild(pill);
        });
        content.appendChild(srcWrap);
      }

      row.appendChild(avatar);
      row.appendChild(content);
      chat.appendChild(row);
      chatScroll.scrollTop = chatScroll.scrollHeight;
      return row;
    }
  </script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(
        HTML_PAGE,
        llm_enabled=bool(OPENAI_API_KEY and OpenAI is not None),
        model=LLM_MODEL,
    )


@app.route("/health")
def health():
    return jsonify(status="ok", panels_indexed=len(load_dashboard_catalog()))


@app.route("/api/chat", methods=["POST"])
def chat():
    body = request.get_json(silent=True) or {}
    question = (body.get("question") or "").strip()
    if not question:
        return jsonify(error="Please provide a question."), 400

    catalog = load_dashboard_catalog()
    client = get_llm_client()
    try:
        selected = select_panels_llm(client, question, catalog) if client else select_panels_keyword(question, catalog)
    except Exception:
        selected = select_panels_keyword(question, catalog)

    fetched = fetch_panel_data(selected)
    try:
        answer = synthesize_answer(client, question, fetched)
    except Exception:
        answer = synthesize_answer(None, question, fetched)

    sources = [{"dashboard": x["dashboard"], "panel": x["panel"]} for x in fetched]
    return jsonify(answer=answer, sources=sources, data=fetched)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)
