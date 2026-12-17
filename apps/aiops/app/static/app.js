"use strict";

(() => {
  const state = {
    status: null,
    services: [],
    selectedKey: null,
    alerts: [],
    links: null,
    busy: false,
    lastTriage: null,
    askBusy: false,
    grafanaUrl: "http://localhost:3000",
    lastDiscovery: null,
  };

  const $ = (id) => document.getElementById(id);

  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key === "href") node.setAttribute("href", value);
      else if (key === "target") node.setAttribute("target", value);
      else if (key === "rel") node.setAttribute("rel", value);
      else if (key === "type") node.setAttribute("type", value);
      else if (value === true) node.setAttribute(key, "");
      else node.setAttribute(key, String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  };

  const keyOf = (service) => `${service.environment}::${service.service}`;

  const selectedService = () => state.services.find((item) => keyOf(item) === state.selectedKey) || null;

  const formatTime = (value) => {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  };

  const fmtNumber = (value, digits = 2) => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "n/a";
    return Number(value).toFixed(digits);
  };

  const wikiCategory = (category) => String(category || "unknown").replace(/_/g, " ");

  let toastTimer = null;
  const toast = (message, isError = false) => {
    const node = $("toast");
    node.textContent = message;
    node.classList.toggle("error", Boolean(isError));
    node.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      node.hidden = true;
    }, 3800);
  };

  const api = async (path, options = {}) => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), options.timeoutMs || 45000);
    try {
      const response = await fetch(path, {
        ...options,
        headers: { "Content-Type": "application/json", ...(options.headers || {}) },
        signal: controller.signal,
      });
      const text = await response.text();
      let payload = null;
      try {
        payload = text ? JSON.parse(text) : null;
      } catch (_) {
        payload = null;
      }
      if (!response.ok) {
        const detail =
          (payload && (payload.detail || payload.message)) ||
          (typeof payload === "string" ? payload : "") ||
          `Request failed (${response.status})`;
        const error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
        error.status = response.status;
        throw error;
      }
      return payload;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("Request timed out");
      throw error;
    } finally {
      window.clearTimeout(timeout);
    }
  };

  // ---------------------------------------------------------------- status
  const renderStatus = () => {
    const bar = $("status-bar");
    bar.replaceChildren();
    const status = state.status;
    if (!status) {
      bar.append(el("span", { class: "status-item", text: "Connecting…" }));
      return;
    }
    const llm = status.llm || {};
    bar.append(
      el(
        "span",
        { class: "status-item", title: llm.enabled ? "LLM enrichment enabled" : "Offline heuristic mode" },
        el("span", { class: "dot ok" }),
        "AI: ",
        el("strong", { text: llm.enabled ? `LLM · ${llm.model || "configured"}` : "Heuristic (offline)" }),
      ),
    );
    for (const [name, ok] of Object.entries(status.backends || {})) {
      bar.append(
        el(
          "span",
          { class: "status-item", title: ok ? `${name} reachable` : `${name} unreachable` },
          el("span", { class: `dot ${ok ? "ok" : "down"}` }),
          name,
        ),
      );
    }
    bar.append(
      el(
        "span",
        { class: "status-item", title: `Last discovery: ${status.last_discovery || "not yet"}` },
        "Services: ",
        el("strong", { text: String(status.services_discovered ?? 0) }),
      ),
    );
    if (status.discovery_error) {
      bar.append(el("span", { class: "status-item", title: status.discovery_error }, el("span", { class: "dot down" }), "discovery warning"));
    }
    if (status.public_grafana_url) state.grafanaUrl = status.public_grafana_url;
    $("grafana-link").href = state.grafanaUrl;
  };

  // ---------------------------------------------------------------- services
  const renderServices = () => {
    const list = $("services-list");
    list.replaceChildren();
    $("services-meta").textContent = state.services.length
      ? `${state.services.length} service${state.services.length === 1 ? "" : "s"} · updated ${formatTime(state.lastDiscovery || state.status?.last_discovery)}`
      : "No services discovered yet";
    if (!state.services.length) {
      list.append(
        el("div", { class: "service-empty" }, "Waiting for OTLP traces and metrics. Services appear automatically within one discovery cycle."),
      );
      return;
    }
    for (const service of state.services) {
      const selected = keyOf(service) === state.selectedKey;
      const signals = service.signals || {};
      const card = el(
        "button",
        {
          type: "button",
          class: `service-card${selected ? " selected" : ""}`,
          "aria-pressed": selected ? "true" : "false",
          onclick: () => selectService(keyOf(service)),
        },
        el(
          "div",
          { class: "service-card-top" },
          el("span", { class: "service-name", text: service.service }),
          el("span", { class: `badge runtime-${service.runtime}`, text: service.runtime_title || service.runtime }),
        ),
        el(
          "div",
          { class: "signal-row" },
          el("span", { class: `signal traces${signals.traces ? " on" : ""}`, text: "traces" }),
          el("span", { class: `signal metrics${signals.metrics ? " on" : ""}`, text: "metrics" }),
          el("span", { class: `signal logs${signals.logs ? " on" : ""}`, text: "logs" }),
          el("span", { class: "signal", text: service.environment }),
        ),
        el(
          "div",
          { class: "service-foot" },
          service.dashboard_url
            ? el(
                "a",
                {
                  href: service.dashboard_url,
                  target: "_blank",
                  rel: "noopener",
                  text: "Open 360 dashboard ↗",
                  onclick: (event) => event.stopPropagation(),
                },
              )
            : el("span", { text: service.dashboard_error ? "Dashboard error" : "Dashboard pending" }),
          el("span", { text: `${service.metric_count ?? 0} metrics` }),
        ),
      );
      list.append(card);
    }
  };

  const syncSelectors = () => {
    const serviceNames = [...new Set(state.services.map((item) => item.service))].sort();
    const select = $("service-select");
    select.replaceChildren();
    for (const name of serviceNames) {
      const option = el("option", { value: name, text: name });
      select.append(option);
    }
    const current = selectedService();
    if (current) select.value = current.service;
    select.disabled = !serviceNames.length;

    const envSelect = $("environment-select");
    envSelect.replaceChildren();
    const envs = [...new Set(state.services.map((item) => item.environment))].sort();
    for (const env of envs) {
      envSelect.append(el("option", { value: env, text: env || "default" }));
    }
    if (current) envSelect.value = current.environment;
    envSelect.disabled = envs.length <= 1;
  };

  const clearTriage = () => {
    state.lastTriage = null;
    $("triage-result").hidden = true;
    $("triage-result").replaceChildren();
    $("triage-placeholder").hidden = false;
  };

  const renderQuickLinks = () => {
    const container = $("quick-links");
    container.replaceChildren();
    const service = selectedService();
    const openBtn = $("dashboard-open-btn");
    if (!service) {
      openBtn.hidden = true;
      return;
    }
    const links = state.links;
    if (service.dashboard_url) {
      openBtn.hidden = false;
      openBtn.onclick = () => window.open(service.dashboard_url, "_blank", "noopener");
    } else {
      openBtn.hidden = true;
    }
    const append = (label, href) => {
      if (!href) return;
      container.append(el("a", { class: "quick-link", href, target: "_blank", rel: "noopener", text: label }));
    };
    if (links) {
      append("Grafana Explore · errors", links.prometheus);
      append("Explore · logs", links.loki);
      append("Explore · failed traces", links.tempo);
    }
    const g = state.grafanaUrl.replace(/\/$/, "");
    const env = service.environment || "default";
    append("Service 360 (template)", `${g}/d/service-360?var-service=${encodeURIComponent(service.service)}&var-environment=${encodeURIComponent(env)}&from=now-1h&to=now`);
    append(`Runtime · ${service.runtime_title || "generic"}`, `${g}/d/runtime-${encodeURIComponent(service.runtime)}?var-service=${encodeURIComponent(service.service)}&var-environment=${encodeURIComponent(env)}&from=now-1h&to=now`);
    append("Platform overview", `${g}/d/platform-overview?from=now-1h&to=now`);
  };

  const selectService = async (key) => {
    if (state.busy) return;
    state.selectedKey = key;
    const service = selectedService();
    $("service-select").value = service ? service.service : "";
    $("environment-select").value = service ? service.environment : "";
    renderServices();
    renderQuickLinks();
    clearTriage();
    $("ask-answer").hidden = true;
    $("ask-input").value = "";
    state.links = null;
    if (!service) return;
    try {
      const env = service.environment && service.environment !== "default" ? service.environment : "";
      const query = new URLSearchParams({ service: service.service });
      if (env) query.set("environment", env);
      state.links = await api(`/api/explore-links?${query.toString()}`);
      renderQuickLinks();
    } catch (_) {
      // Explore links are a convenience; ignore failures.
    }
  };

  // ---------------------------------------------------------------- triage
  const renderConfidence = (confidence) => {
    const value = Math.max(0, Math.min(1, Number(confidence) || 0));
    return el(
      "div",
      { class: "confidence", title: "Confidence heuristic from corroborating evidence sources" },
      el("span", { text: "Confidence" }),
      el("progress", { max: "1", value: String(value), "aria-label": "Confidence" }),
      el("strong", { text: `${Math.round(value * 100)}%` }),
    );
  };

  const renderTriage = (result) => {
    state.lastTriage = result;
    const root = $("triage-result");
    root.replaceChildren();
    const cited = new Set(result.cited_evidence_ids || []);
    const mode = result.mode === "llm" ? `LLM · ${result.model || "model"}` : "Heuristic · offline";

    const top = el(
      "div",
      { class: "triage-top" },
      el(
        "div",
        { class: "triage-title" },
        el("h2", { text: `${result.service} · incident triage` }),
        el("span", { class: `badge category cat-${result.category}`, text: wikiCategory(result.category) }),
        el("span", { class: `badge mode-${result.mode}`, text: mode }),
      ),
      el("div", { class: "triage-meta" }, el("span", { text: `Window ${result.window?.minutes ?? "?"}m` }), el("span", { text: `Generated ${formatTime(result.generated_at)}` }), el("span", { text: `${result.elapsed_ms ?? "—"} ms` })),
    );

    const conf = renderConfidence(result.confidence);
    const summary = el("p", { class: "summary-text", text: result.summary || "No summary returned." });
    const cause = el(
      "div",
      { class: "cause-box" },
      el("span", { class: "label", text: "Likely cause" }),
      el("p", { text: result.likely_cause || "No likely cause returned." }),
    );

    const evidenceList = el("ul", { class: "evidence-list" });
    for (const entry of result.evidence || []) {
      evidenceList.append(
        el(
          "li",
          { class: `evidence-item${cited.has(entry.id) ? " cited" : ""}` },
          el("span", { class: "evidence-id", text: entry.id }),
          el(
            "div",
            { class: "evidence-body" },
            el("div", { class: "evidence-source", text: `${entry.source}${cited.has(entry.id) ? " · cited" : ""}` }),
            el("div", { class: "evidence-summary", text: entry.summary }),
          ),
        ),
      );
    }
    const evidenceCol = el("div", {}, el("h3", { text: "Evidence" }), evidenceList);

    const rightCol = el(
      "div",
      {},
      el("h3", { text: "Recommended next steps" }),
      el("ol", { class: "steps-list" }, ...(result.next_steps || []).map((step) => el("li", { text: step }))),
    );

    const queries = el("div", { class: "query-list" });
    for (const item of result.generated_queries || []) {
      const copyBtn = el("button", {
        type: "button",
        class: "copy-btn",
        text: "Copy",
        onclick: async () => {
          try {
            await navigator.clipboard.writeText(item.query);
            toast("Query copied to clipboard");
          } catch (_) {
            toast("Clipboard not available; select and copy manually", true);
          }
        },
      });
      queries.append(
        el(
          "div",
          { class: "query-item" },
          el(
            "div",
            { class: "query-head" },
            el("span", { class: "badge", text: item.kind }),
            el("span", { class: "query-purpose", text: item.purpose || "" }),
            copyBtn,
          ),
          el("pre", { class: "query-code", text: item.query || "" }),
        ),
      );
    }

    const warnings = Array.isArray(result.warnings) && result.warnings.length
      ? el("p", { class: "warnings", text: `Notes: ${result.warnings.join(", ")}` })
      : null;

    root.append(
      top,
      el("div", {}, conf, summary),
      cause,
      el("div", { class: "result-grid" }, evidenceCol, rightCol),
      el("div", {}, el("h3", { text: "Suggested queries · suggestions only, never auto-executed" }), queries),
      warnings,
    );
    root.hidden = false;
    $("triage-placeholder").hidden = true;
  };

  const renderTriageLoading = () => {
    const root = $("triage-result");
    root.replaceChildren(
      el(
        "div",
        { class: "loading-block" },
        el("span", { class: "spinner" }),
        "Collecting Prometheus metrics, Loki logs, Tempo traces, and alert state…",
      ),
    );
    root.hidden = false;
    $("triage-placeholder").hidden = true;
  };

  const runTriage = async () => {
    const service = selectedService();
    if (!service) {
      toast("Select a service first", true);
      return;
    }
    if (state.busy) return;
    state.busy = true;
    const button = $("triage-btn");
    button.disabled = true;
    button.textContent = "Analyzing…";
    renderTriageLoading();
    try {
      const env = service.environment && service.environment !== "default" ? service.environment : null;
      const result = await api("/api/triage", {
        method: "POST",
        body: JSON.stringify({
          service: service.service,
          environment: env,
          window_minutes: Number($("window-select").value) || 30,
          use_llm: true,
        }),
      });
      renderTriage(result);
      await loadAlerts();
    } catch (error) {
      $("triage-result").hidden = true;
      $("triage-placeholder").hidden = false;
      toast(`Triage failed: ${error.message}`, true);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Run triage";
    }
  };

  const generateDashboard = async () => {
    const service = selectedService();
    if (!service) {
      toast("Select a service first", true);
      return;
    }
    if (state.busy) return;
    state.busy = true;
    const button = $("dashboard-btn");
    button.disabled = true;
    button.textContent = "Generating…";
    try {
      const env = service.environment && service.environment !== "default" ? service.environment : null;
      const result = await api("/api/dashboards/generate", {
        method: "POST",
        body: JSON.stringify({ service: service.service, environment: env, force: true }),
      });
      if (result.errors && result.errors.length) {
        toast(`Dashboard error: ${result.errors[0]}`, true);
      } else {
        toast(`Dashboard ready for ${service.service}`);
      }
      await loadServices();
      const refreshed = selectedService();
      if (refreshed) {
        state.selectedKey = keyOf(refreshed);
        renderServices();
        syncSelectors();
        renderQuickLinks();
      }
    } catch (error) {
      toast(`Dashboard generation failed: ${error.message}`, true);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Generate dashboard";
    }
  };

  // ---------------------------------------------------------------- ask
  const renderAskAnswer = (result) => {
    const container = $("ask-answer");
    container.replaceChildren();
    const mode = result.mode === "llm" ? `LLM · ${result.model || "model"}` : "Heuristic · offline";
    container.append(el("div", { text: result.answer || "No answer returned." }));
    const meta = el("div", { class: "meta" });
    meta.append(el("span", { text: `Mode: ${mode}` }));
    if (result.cited_evidence_ids && result.cited_evidence_ids.length) {
      meta.append(el("span", { text: ` · Cited: ${result.cited_evidence_ids.join(", ")}` }));
    }
    if (result.warnings && result.warnings.length) {
      meta.append(el("span", { text: ` · Notes: ${result.warnings.join(", ")}` }));
    }
    container.append(meta);
    container.hidden = false;
  };

  const runAsk = async (event) => {
    event.preventDefault();
    const service = selectedService();
    const question = $("ask-input").value.trim();
    if (!service) {
      toast("Select a service first", true);
      return;
    }
    if (question.length < 2) {
      toast("Type a question first", true);
      return;
    }
    if (state.askBusy) return;
    state.askBusy = true;
    const button = $("ask-btn");
    button.disabled = true;
    button.textContent = "Thinking…";
    const container = $("ask-answer");
    container.replaceChildren(el("div", { class: "loading-block" }, el("span", { class: "spinner" }), "Collecting evidence and answering…"));
    container.hidden = false;
    try {
      const env = service.environment && service.environment !== "default" ? service.environment : null;
      const result = await api("/api/ask", {
        method: "POST",
        body: JSON.stringify({
          question,
          service: service.service,
          environment: env,
          window_minutes: Number($("window-select").value) || 30,
          use_llm: true,
        }),
      });
      renderAskAnswer(result);
    } catch (error) {
      container.hidden = true;
      toast(`Ask failed: ${error.message}`, true);
    } finally {
      state.askBusy = false;
      button.disabled = false;
      button.textContent = "Ask";
    }
  };

  // ---------------------------------------------------------------- alerts
  const loadAlerts = async () => {
    try {
      const payload = await api("/api/alerts?limit=60");
      state.alerts = payload.alerts || [];
      renderAlerts(payload.active || []);
    } catch (_) {
      // non-fatal
    }
  };

  const renderAlerts = (active) => {
    const list = $("alerts-list");
    list.replaceChildren();
    if (!active.length) {
      list.append(el("div", { class: "alert-empty" }, "No firing alerts. Alertmanager posts firing and resolved alerts here; firing alerts are auto-triaged and annotated in Grafana."));
      return;
    }
    const sorted = [...active].sort((a, b) => (a.severity === "critical" ? -1 : 1) - (b.severity === "critical" ? -1 : 1));
    for (const alert of sorted) {
      const card = el(
        "div",
        { class: `alert-card severity-${alert.severity || "warning"}` },
        el(
          "div",
          { class: "alert-card-top" },
          el("span", { class: `badge severity-${alert.severity || "warning"}`, text: alert.severity || "warning" }),
          el("span", { class: "alert-name", text: alert.alertname || "Alert" }),
          alert.service_name ? el("span", { class: "badge", text: alert.service_name }) : null,
          el("span", { class: "muted", text: formatTime(alert.received_at) }),
        ),
        alert.summary ? el("p", { class: "alert-summary", text: alert.summary }) : null,
      );
      if (alert.triage) {
        card.append(
          el(
            "div",
            { class: "alert-triage" },
            el("strong", { text: "AI triage: " }),
            `${alert.triage.likely_cause} (${Math.round((alert.triage.confidence || 0) * 100)}% · ${alert.triage.mode})`,
          ),
        );
      }
      list.append(card);
    }
  };

  // ---------------------------------------------------------------- data loading
  const loadStatus = async () => {
    state.status = await api("/api/status");
    renderStatus();
  };

  const loadServices = async () => {
    const payload = await api("/api/services");
    state.services = payload.services || [];
    state.lastDiscovery = payload.last_discovery || state.lastDiscovery;
    if (!state.selectedKey || !selectedService()) {
      const params = new URLSearchParams(window.location.search);
      const requested = params.get("service");
      const requestedEnv = params.get("environment");
      const match =
        state.services.find((item) => item.service === requested && (!requestedEnv || item.environment === requestedEnv)) ||
        state.services.find((item) => item.service === requested) ||
        state.services[0];
      state.selectedKey = match ? keyOf(match) : null;
    }
    renderServices();
    syncSelectors();
    if (selectedService()) {
      const service = selectedService();
      const env = service.environment && service.environment !== "default" ? service.environment : "";
      const query = new URLSearchParams({ service: service.service });
      if (env) query.set("environment", env);
      try {
        state.links = await api(`/api/explore-links?${query.toString()}`);
      } catch (_) {
        state.links = null;
      }
    }
    renderQuickLinks();
  };

  const refreshAll = async (manual = false) => {
    const refreshBtn = $("refresh-btn");
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Refreshing…";
    try {
      if (manual) {
        await api("/api/discover/refresh", { method: "POST", timeoutMs: 60000 });
      }
      await loadStatus();
      await Promise.all([loadServices(), loadAlerts()]);
      if (manual) toast("Discovery refreshed");
    } catch (error) {
      toast(`Refresh failed: ${error.message}`, true);
    } finally {
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Refresh";
    }
  };

  // ---------------------------------------------------------------- wiring
  const init = () => {
    $("refresh-btn").addEventListener("click", () => refreshAll(true));
    $("triage-btn").addEventListener("click", runTriage);
    $("dashboard-btn").addEventListener("click", generateDashboard);
    $("ask-form").addEventListener("submit", runAsk);
    $("service-select").addEventListener("change", (event) => {
      const name = event.target.value;
      const match = state.services.find((item) => item.service === name);
      if (match) selectService(keyOf(match));
    });
    $("environment-select").addEventListener("change", (event) => {
      const env = event.target.value;
      const current = selectedService();
      const match = state.services.find((item) => item.service === (current ? current.service : $("service-select").value) && item.environment === env);
      if (match) selectService(keyOf(match));
    });
    for (const button of document.querySelectorAll(".chip-btn")) {
      button.addEventListener("click", () => {
        $("ask-input").value = button.dataset.question || "";
        $("ask-input").focus();
      });
    }
    window.addEventListener("error", (event) => {
      if (event.message) toast(`UI error: ${event.message}`, true);
    });
    refreshAll(false);
    window.setInterval(() => {
      if (state.busy || state.askBusy || document.hidden) return;
      loadAlerts();
      loadStatus().catch(() => {});
    }, 30000);
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
