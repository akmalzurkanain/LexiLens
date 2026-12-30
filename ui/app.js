/* LexiLens Monitor 2 Companion Frontend */

const state = {
  activeProfile: "general",
  profiles: [],
  revealAll: false,
  handsFreeAutoReveal: localStorage.getItem("lexilens_hands_free") === "1",
  autoTts: localStorage.getItem("lexilens_auto_tts") === "1",
  autoWatch: false,
  autoWatchInterval: 0.8,
  hudSettingsDirty: false,
  translatorSettingsDirty: false,
  liveFrozen: false,
  isHoveringReader: false,
  hoverReleaseTimer: null,
  pendingPayload: null,
  revealedSurfaces: new Set(),
  revealedSentenceText: null,
  currentAnalysis: null,
  screenBlocks: [],
  selectedBlockIdx: 0,
  vocabItems: [],
  savedKeys: new Set(),
  quizCards: [],
  quizIndex: 0,
  ws: null,
  // v1.2.4 upgraded Tab 1 Live Feed + Self-Learning + Known Words
  liveFeedTab: "now",
  currentScreenLines: [],
  liveFeed: [],
  feedShowRomaji: localStorage.getItem("lexilens_feed_romaji") !== "0",
  feedShowFurigana: localStorage.getItem("lexilens_feed_furigana") !== "0",
  feedFrozen: false,
  feedHoverFrozen: false,
  expandedFeedKey: null,
  selectedFeedTokenIdx: 0,
  editingOverrideKey: null,
  knownWords: new Set(),
  seenCounts: {},
  // v1.3.0 in-app update & auto-restart modal
  canRestart: false,
  pendingRestartVersion: null,
  latestUpdateInfo: null,
  lastAppliedUpdate: null,
  updateModalBusy: false,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, durationMs = 2600) {
  const container = $("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), durationMs);
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errData = await res.json();
      detail = errData.detail || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

function vocabKey(surface, profile) {
  return `${surface}::${profile}`;
}

// ---------------------------------------------------------------------------
// Initialization & Live Monitor 1 -> Monitor 2 WebSocket
// ---------------------------------------------------------------------------

const TAB_TITLES = {
  overlay: "Live Overlay",
  capture: "Companion Learn",
  vocab: "Saved Words",
  quiz: "Quiz",
  settings: "Settings & Privacy",
};

function applyTheme(theme) {
  const mode = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", mode);
  try {
    localStorage.setItem("lexilens_theme", mode);
  } catch (_) {}
  const sun = $("themeIconSun");
  const moon = $("themeIconMoon");
  if (sun) sun.classList.toggle("hidden", mode === "light");
  if (moon) moon.classList.toggle("hidden", mode === "dark");
}

function updatePrivacyRedactionPreview() {
  const name = ($("hudPlayerNameInput") && $("hudPlayerNameInput").value.trim()) || "Player";
  const redactUid = !$("hudRedactUidCheck") || $("hudRedactUidCheck").checked;
  const redactPlayer = !$("hudRedactPlayerCheck") || $("hudRedactPlayerCheck").checked;
  const pEl = $("prevPlayerText");
  const uEl = $("prevUidText");
  const pathEl = $("prevPathText");
  const tag = $("privacyStatusTag");
  if (pEl) {
    pEl.innerHTML = redactPlayer
      ? `<span class="m3-redact-chip">[PLAYER]</span>`
      : escapeHtml(name);
  }
  if (uEl) {
    uEl.innerHTML = redactUid
      ? `<span class="m3-redact-chip">UID:[REDACTED]</span> &middot; <span class="m3-redact-chip">[UUID]</span>`
      : "UID: 100482913 &middot; 550e8400-...";
  }
  if (pathEl) {
    pathEl.innerHTML = (redactUid || redactPlayer)
      ? `<span class="m3-redact-chip">C:\\Users\\[USER]\\Desktop\\LexiLens</span>`
      : "C:\\Users\\Player\\Desktop\\LexiLens";
  }
  if (tag) {
    tag.textContent = (redactUid && redactPlayer) ? "Protected" : "Partial";
  }
}

function redactTextForClipboard(rawText) {
  let out = String(rawText || "");
  if (!out) return out;
  const playerName = ($("hudPlayerNameInput") && $("hudPlayerNameInput").value.trim()) || "";
  const redactUid = !$("hudRedactUidCheck") || $("hudRedactUidCheck").checked;
  const redactPlayer = !$("hudRedactPlayerCheck") || $("hudRedactPlayerCheck").checked;
  if (redactPlayer && playerName.length >= 2) {
    const escaped = playerName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(new RegExp(escaped, "gi"), "[PLAYER]");
  }
  if (redactUid) {
    out = out.replace(/(?:UID|Uの|UUID)\s*[:：=]?\s*[0-9A-Za-z\-]{6,}/gi, "UID:[REDACTED]");
    out = out.replace(/\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b/g, "[UUID]");
    out = out.replace(/(?<!\d)\d{9,14}(?!\d)/g, "[UID]");
  }
  if (redactUid || redactPlayer) {
    out = out.replace(/([A-Za-z]:)(\\\\|\\|\/)Users\2(?!(?:Public|Default(?:\s+User)?|All\s+Users|\[USER\]|\[PLAYER\])(?:\2|$))([^\\/'\"\s<>|?*:]+)/gi, "$1$2Users$2[USER]");
    out = out.replace(/(?<![A-Za-z0-9_])(\/(?:home|Users))\/(?!(?:Public|Shared|\[USER\]|\[PLAYER\])(?:\/|$))([^/\\'\"\s<>|?*:]+)/g, "$1/[USER]");
  }
  return out;
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if ($("pageTitle") && TAB_TITLES[tabName]) {
    $("pageTitle").textContent = TAB_TITLES[tabName];
  }
  if (tabName === "vocab") refreshVocab();
  if (tabName === "quiz") loadQuizDeck();
  if (tabName === "overlay") refreshWindows();
}

async function initApp() {
  let savedTheme = "dark";
  try {
    savedTheme = localStorage.getItem("lexilens_theme") || "dark";
  } catch (_) {}
  applyTheme(savedTheme);
  bindEvents();
  await loadStatus();
  await refreshWindows();
  connectWebSocket();
  await refreshVocab();
  await analyzeCurrentText();
  checkUpdateQuietly();
  setInterval(() => {
    const ovTab = $("tab-overlay");
    if (ovTab && ovTab.classList.contains("active")) refreshWindows();
  }, 5000);
}

function applyAppVersion(ver) {
  if (!ver) return;
  const clean = String(ver).replace(/^v/i, "");
  state.appVersion = clean;
  if ($("appVersionBadge")) $("appVersionBadge").textContent = `v${clean}`;
  document.title = `LexiLens v${clean} — Game & Media Companion`;
}

async function checkUpdateQuietly() {
  try {
    const info = await apiJson("/api/app/update-check");
    if (info && info.current_version) applyAppVersion(info.current_version);
    const btn = $("checkUpdateBtn");
    if (btn && info && info.update_available && info.latest_version) {
      btn.classList.add("btn-update-available");
      btn.title = `New release v${info.latest_version} available — click to update in place`;
    }
  } catch (_) {}
}

async function refreshWindows() {
  try {
    const data = await apiJson("/api/hud/windows");
    const sel = $("windowTargetSelect");
    const hint = $("windowTargetHint");
    const target = data.target || {};
    const wins = data.windows || [];
    state.windowMode = data.window_mode || target.mode || "auto";
    state.openWindows = wins;

    if (sel) {
      let smartLabel = "✨ Smart (Auto-Detect Game)";
      if (target.auto_detected && target.window) {
        smartLabel = `✨ ${target.label}`;
      } else if (state.windowMode === "auto" && target.label) {
        smartLabel = `✨ Smart: ${target.label}`;
      }

      const opts = [`<option value="auto">${escapeHtml(smartLabel)}</option>`];
      if (wins.length) {
        const winOpts = wins.map((w) => {
          const val = `win:${w.hwnd}`;
          const isMatchedManual =
            state.windowMode === "manual" &&
            target.window &&
            Number(target.window.hwnd) === Number(w.hwnd);
          const lbl = isMatchedManual
            ? `${w.title} — ${w.process_name || "window"} (${w.width}×${w.height}) [Manual]`
            : `${w.title} — ${w.process_name || "window"} (${w.width}×${w.height})`;
          return `<option value="${escapeHtml(val)}">${escapeHtml(lbl)}</option>`;
        });
        opts.push(`<optgroup label="Open Windows">${winOpts.join("")}</optgroup>`);
      }
      opts.push(`<option value="monitor">🖥 Entire Monitor 1 (Fallback)</option>`);
      sel.innerHTML = opts.join("");

      if (state.windowMode === "monitor") {
        sel.value = "monitor";
      } else if (state.windowMode === "manual" && target.window) {
        sel.value = `win:${target.window.hwnd}`;
      } else {
        sel.value = "auto";
      }
    }

    if ($("pauseOnUnfocusedCheck") && typeof data.pause_on_unfocused === "boolean") {
      $("pauseOnUnfocusedCheck").checked = data.pause_on_unfocused;
    }

    if (hint) {
      if (target.status === "matched") {
        hint.textContent = `Tracking ${target.label}. Overlay pauses automatically when you Alt+Tab.`;
      } else if (target.status === "background") {
        hint.textContent = `Game found in background (${target.label}) — overlay paused until you focus it.`;
      } else if (target.status === "monitor") {
        hint.textContent = "Capturing Entire Monitor 1. Switch to Smart or pick a game window to avoid reading your browser.";
      } else {
        hint.textContent = `${target.label || "Waiting for game window…"} Open the game, or pick any open window above to override manually.`;
      }
    }

    updateLiveSessionStatusPill(target);
  } catch (_) {}
}

function updateLiveSessionStatusPill(target) {
  const pill = $("liveSessionStatus");
  if (!pill) return;
  const t = target || state.lastWindowTarget || {};
  if (target) state.lastWindowTarget = target;

  pill.className = "target-status-pill";
  if (!state.liveSessionActive) {
    pill.textContent = "Stopped";
    return;
  }
  if (t.status === "matched") {
    pill.classList.add("status-matched");
    pill.textContent = t.auto_detected ? "Active [Auto-Detected]" : "Active [Manual]";
  } else if (t.status === "monitor") {
    pill.classList.add("status-matched");
    pill.textContent = "Active [Monitor 1]";
  } else if (t.status === "background") {
    pill.classList.add("status-background");
    pill.textContent = "Paused (Alt+Tabbed)";
  } else {
    pill.classList.add("status-waiting");
    pill.textContent = "Waiting for Game…";
  }
}

function _feedTokenKey(tok) {
  return String((tok && (tok.base_form || tok.surface)) || "").trim();
}

function _buildFeedJapaneseHtml(item) {
  const tokens = Array.isArray(item.tokens) ? item.tokens : [];
  const raw = item.sentence || "";
  if (!tokens.length) return escapeHtml(raw);
  return tokens
    .map((tok) => {
      const surf = String(tok.surface || "");
      const read = String(tok.reading || "");
      const key = _feedTokenKey(tok);
      const isKnown = key && state.knownWords.has(key);
      const hasKanji = /[\u4e00-\u9fff]/.test(surf);
      const showRt = state.feedShowFurigana && !isKnown && hasKanji && read && read !== surf;
      const cls = isKnown ? " class=\"live-feed-known-tok\"" : "";
      if (showRt) {
        return `<ruby${cls}>${escapeHtml(surf)}<rt>${escapeHtml(read)}</rt></ruby>`;
      }
      return `<span${cls}>${escapeHtml(surf)}</span>`;
    })
    .join("");
}

function _buildFeedRomajiText(item) {
  const tokens = Array.isArray(item.tokens) ? item.tokens : [];
  if (!tokens.length) return item.sentence_romaji || "";
  const parts = [];
  for (const tok of tokens) {
    const rom = String(tok.romaji || "").trim();
    if (!rom) continue;
    const key = _feedTokenKey(tok);
    const isKnown = key && state.knownWords.has(key);
    parts.push(isKnown ? `<span class="live-feed-known-tok">${escapeHtml(rom)}</span>` : escapeHtml(rom));
  }
  return parts.join(" ");
}

function _updateFeedFreezePill() {
  const pill = $("feedFreezePill");
  if (!pill) return;
  const activeFreeze = state.feedFrozen || state.feedHoverFrozen;
  pill.classList.toggle("frozen", activeFreeze);
  if (state.feedFrozen) {
    pill.textContent = "▶ Resume";
  } else if (state.feedHoverFrozen) {
    pill.textContent = "⏸ Hover-Paused";
  } else {
    pill.textContent = "⏸ Freeze";
  }
}

function _updateFeedTabButtons() {
  const nowBtn = $("feedTabNowBtn");
  const histBtn = $("feedTabHistoryBtn");
  if (nowBtn) {
    nowBtn.classList.toggle("active", state.liveFeedTab === "now");
    nowBtn.setAttribute("aria-selected", String(state.liveFeedTab === "now"));
  }
  if (histBtn) {
    histBtn.classList.toggle("active", state.liveFeedTab === "history");
    histBtn.setAttribute("aria-selected", String(state.liveFeedTab === "history"));
  }
  if ($("feedNowCount")) $("feedNowCount").textContent = String((state.currentScreenLines || []).length);
  if ($("feedHistoryCount")) $("feedHistoryCount").textContent = String((state.liveFeed || []).length);
  if ($("feedRomajiCheck")) $("feedRomajiCheck").checked = Boolean(state.feedShowRomaji);
  if ($("feedFuriganaCheck")) $("feedFuriganaCheck").checked = Boolean(state.feedShowFurigana);
}

function renderLiveFeed() {
  const listEl = $("liveFeedList");
  if (!listEl) return;
  _updateFeedTabButtons();
  _updateFeedFreezePill();

  const lines = state.liveFeedTab === "history"
    ? (Array.isArray(state.liveFeed) ? state.liveFeed : [])
    : (Array.isArray(state.currentScreenLines) ? state.currentScreenLines : []);

  if (!lines.length) {
    listEl.innerHTML =
      state.liveFeedTab === "history"
        ? `<div class="empty-state">No translated history yet. Lines seen on Monitor 1 will be saved here cleanly (deduplicated).</div>`
        : `<div class="empty-state">No active lines on screen right now. Launch your game, select it above (or use Smart Auto-Detect), and press <strong>Start Live Overlay</strong>.</div>`;
    return;
  }

  listEl.innerHTML = lines
    .map((item, idx) => {
      const sentence = String(item.sentence || "");
      const spk = item.speaker_en || item.speaker || "";
      const kind = String(item.kind || "hud").toLowerCase();
      const zone = String(item.zone || (kind === "dialogue" ? "Dialogue" : "HUD"));
      const zoneCls = kind === "dialogue" ? "zone-dialogue" : (zone.toLowerCase().includes("quest") ? "zone-quest" : "");
      const src = String(item.translation_source || "gloss").toLowerCase();
      const mk = String(item.match_kind || "").toLowerCase();
      let srcLabel = src === "live_cache" ? "LIVE" : src.toUpperCase();
      let srcCls = src === "live_cache" ? "live" : src;
      if (src === "db" && mk === "learned_ocr") {
        srcLabel = "LEARNED";
        srcCls = "learned";
      } else if (src === "override") {
        srcLabel = "OVERRIDE";
        srcCls = "override";
      }

      const isExpanded = state.expandedFeedKey === sentence;
      const isEditing = state.editingOverrideKey === sentence;
      const tokens = Array.isArray(item.tokens) ? item.tokens : [];
      const enText = item.display_translation || "—";
      const jpHtml = _buildFeedJapaneseHtml(item);
      const romajiHtml = state.feedShowRomaji ? _buildFeedRomajiText(item) : "";

      let expandHtml = "";
      if (isExpanded && tokens.length) {
        const contentTokens = tokens.filter((t) => String(t.pos || "").toLowerCase() !== "punctuation");
        const safeList = contentTokens.length ? contentTokens : tokens;
        const tokIdx = Math.min(state.selectedFeedTokenIdx, safeList.length - 1);
        const selTok = safeList[tokIdx];
        const selKey = _feedTokenKey(selTok);
        const selKnown = selKey && state.knownWords.has(selKey);
        const selSeen = selKey ? (state.seenCounts[selKey] || 0) : 0;
        const selSaved = state.savedKeys && state.savedKeys.has(vocabKey(selTok.surface, state.activeProfile));

        const chipsHtml = safeList
          .map((t, ti) => {
            const tKey = _feedTokenKey(t);
            const tKnown = tKey && state.knownWords.has(tKey);
            const tSeen = tKey ? (state.seenCounts[tKey] || 0) : 0;
            const sub = state.feedShowRomaji ? (t.romaji || t.reading || "") : (t.reading || "");
            return `
              <button type="button" class="feed-tok-chip ${ti === tokIdx ? "active" : ""} ${tKnown ? "is-known" : ""}" data-feed-idx="${idx}" data-tok-idx="${ti}">
                <span class="feed-tok-surf">${escapeHtml(t.surface || "")}${tKnown ? " ✓" : ""}</span>
                <span class="feed-tok-sub">${escapeHtml(sub)}${tSeen > 1 ? ` · ×${tSeen}` : ""}</span>
              </button>`;
          })
          .join("");

        expandHtml = `
          <div class="live-feed-expand">
            <div class="feed-token-chips">${chipsHtml}</div>
            <div class="feed-tok-detail">
              <div class="feed-tok-detail-info">
                <div><strong>${escapeHtml(selTok.surface || "")}</strong> <span class="muted">${escapeHtml(selTok.reading || "")}${selTok.romaji ? ` · ${escapeHtml(selTok.romaji)}` : ""}${selSeen ? ` · seen ×${selSeen}` : ""}</span></div>
                <div>${escapeHtml(selTok.meaning || "No definition")}</div>
                ${selTok.grammar_hint ? `<div class="muted">${escapeHtml(selTok.grammar_hint)}</div>` : ""}
              </div>
              <div class="feed-tok-detail-btns">
                <button type="button" class="btn btn-secondary btn-xs feed-save-word-btn" data-feed-idx="${idx}" data-tok-idx="${tokIdx}">
                  ${selSaved ? "★ Saved" : "+ Save Word"}
                </button>
                <button type="button" class="btn btn-ghost btn-xs feed-known-word-btn" data-word="${escapeHtml(selKey)}" data-known="${selKnown ? "0" : "1"}">
                  ${selKnown ? "Unmark Known" : "✓ I Know This"}
                </button>
              </div>
            </div>
          </div>`;
      }

      const overrideHtml = isEditing
        ? `
          <form class="live-feed-override-form" data-feed-idx="${idx}">
            <input type="text" class="text-input feed-override-input" value="${escapeHtml(item.display_translation || "")}" placeholder="Enter your better English translation..." />
            <button type="submit" class="btn btn-primary btn-xs">Save Fix</button>
            ${src === "override" ? `<button type="button" class="btn btn-ghost btn-xs feed-override-del-btn" data-feed-idx="${idx}">Reset</button>` : ""}
            <button type="button" class="btn btn-ghost btn-xs feed-override-cancel-btn">Cancel</button>
          </form>`
        : "";

      return `
        <div class="live-feed-item ${kind === "dialogue" ? "is-dialogue" : ""} ${isExpanded ? "is-expanded" : ""}">
          <div class="live-feed-top">
            <div class="live-feed-text" data-expand-idx="${idx}">
              <div class="live-feed-meta">
                <span class="live-feed-zone ${zoneCls}">${escapeHtml(zone)}</span>
                ${spk ? `<span class="live-feed-spk">${escapeHtml(spk)}</span>` : ""}
                <span class="source-pill src-${escapeHtml(srcCls)}">${escapeHtml(srcLabel)}</span>
              </div>
              <div class="live-feed-en">${escapeHtml(enText)}</div>
              <div class="live-feed-jp">${jpHtml}</div>
              ${romajiHtml ? `<div class="live-feed-romaji">${romajiHtml}</div>` : ""}
            </div>
            <div class="live-feed-actions">
              <button type="button" class="btn btn-ghost btn-xs feed-tts-btn" data-tts-text="${escapeHtml(sentence)}" title="Hear Japanese pronunciation">🔊</button>
              <button type="button" class="btn btn-ghost btn-xs feed-fix-btn" data-feed-idx="${idx}" title="Save a personal translation override">✎ Fix</button>
              <button type="button" class="btn btn-secondary btn-xs study-line-btn" data-feed-idx="${idx}">📖 Study →</button>
            </div>
          </div>
          ${overrideHtml}
          ${expandHtml}
        </div>`;
    })
    .join("");
}

async function loadStatus() {
  try {
    const status = await apiJson("/api/status");
    if (status.version) applyAppVersion(status.version);
    if (typeof status.can_restart === "boolean") state.canRestart = status.can_restart;
    state.activeProfile = status.active_profile || "general";
    state.profiles = status.profiles || [];
    renderProfileDropdowns();

    const cap = status.capture || {};
    state.autoWatch = Boolean(cap.auto_watch_enabled);
    if (cap.auto_watch_interval) {
      state.autoWatchInterval = Number(cap.auto_watch_interval);
      const sel = $("autoWatchIntervalSelect");
      if (sel) {
        const match = Array.from(sel.options).find((o) => Number(o.value) === state.autoWatchInterval);
        if (match) sel.value = match.value;
      }
    }
    updateAutoWatchButton();

    if (cap.last_region) {
      $("regLeft").value = cap.last_region.left;
      $("regTop").value = cap.last_region.top;
      $("regWidth").value = cap.last_region.width;
      $("regHeight").value = cap.last_region.height;
      $("regMonitor").value = cap.last_region.monitor_index || 1;
    }

    const monitors = cap.monitors || [];
    $("monitorTopologyInfo").textContent =
      `DPI: ${cap.dpi_mode || "auto"} · ` +
      monitors.map((m) => `#${m.index} (${m.width}x${m.height})`).join("  ");

    if (status.hud) applyHudStatus(status.hud, { forceFormSync: true });
  } catch (err) {
    showToast(`Status error: ${err.message}`);
  }
}

function applyHudStatus(hud, opts = {}) {
  if (!hud) return;
  const syncHudForm = Boolean(opts.forceFormSync) || !state.hudSettingsDirty;
  const syncTrForm = Boolean(opts.forceFormSync) || !state.translatorSettingsDirty;
  if (hud.version) applyAppVersion(hud.version);
  if (typeof hud.can_restart === "boolean") state.canRestart = hud.can_restart;
  const ov = hud.overlay || {};
  state.hudEnabled = Boolean(ov.enabled);
  state.liveSessionActive = Boolean(hud.live_session_active || ov.enabled || hud.auto_watch_enabled);

  const btn = $("hudOverlayBtn");
  const lbl = $("hudOverlayLabel");
  if (btn && lbl) {
    btn.classList.toggle("active", state.hudEnabled);
    btn.setAttribute("aria-pressed", String(state.hudEnabled));
    lbl.textContent = state.hudEnabled ? "ON" : "OFF";
  }

  const sessBtn = $("liveSessionBtn");
  if (sessBtn) {
    sessBtn.textContent = state.liveSessionActive ? "⏹ Stop Live Overlay" : "▶ Start Live Overlay";
    sessBtn.classList.toggle("btn-danger-active", state.liveSessionActive);
  }
  if (typeof hud.auto_watch_enabled === "boolean") {
    state.autoWatch = hud.auto_watch_enabled;
    updateAutoWatchButton();
  }
  if (syncHudForm) {
    if (hud.auto_watch_interval) {
      const iv = Number(hud.auto_watch_interval);
      state.autoWatchInterval = iv;
      if ($("hudSpeedSelect")) {
        const match = Array.from($("hudSpeedSelect").options).find((o) => Number(o.value) === iv);
        if (match) $("hudSpeedSelect").value = match.value;
      }
      if ($("autoWatchIntervalSelect")) {
        const match2 = Array.from($("autoWatchIntervalSelect").options).find((o) => Number(o.value) === iv);
        if (match2) $("autoWatchIntervalSelect").value = match2.value;
      }
    }

    if ($("hudPresetSelect")) $("hudPresetSelect").value = hud.game_preset || "generic";
    if ($("hudScanModeSelect")) $("hudScanModeSelect").value = hud.scan_mode || "dialogue";
    if ($("hudStyleSelect")) $("hudStyleSelect").value = ov.style || "dark_box";
    if ($("hudPlacementSelect")) $("hudPlacementSelect").value = ov.placement || "cover";
    if ($("hudMonitorInput")) $("hudMonitorInput").value = ov.monitor_index || 1;
    if ($("hudFontScaleRange")) {
      const scale = Number(ov.font_scale || 1.0);
      $("hudFontScaleRange").value = String(scale);
      if ($("hudFontScaleVal")) $("hudFontScaleVal").textContent = `${Math.round(scale * 100)}%`;
    }
    if ($("hudOpacityRange")) {
      const op = Number(ov.opacity != null ? ov.opacity : 0.9);
      $("hudOpacityRange").value = String(op);
      if ($("hudOpacityVal")) $("hudOpacityVal").textContent = `${Math.round(op * 100)}%`;
    }
    if ($("hudPlayerNameInput")) $("hudPlayerNameInput").value = hud.player_name || "";
    if ($("hudShowSpeakerCheck")) $("hudShowSpeakerCheck").checked = ov.show_speaker !== false;
    if ($("hudShowHudCoversCheck")) $("hudShowHudCoversCheck").checked = ov.show_hud_covers !== false;
    if ($("hudDbOnlyCheck")) $("hudDbOnlyCheck").checked = hud.overlay_db_only !== false;
    if ($("hudWaitDialogueCheck")) $("hudWaitDialogueCheck").checked = hud.wait_for_dialogue_settle !== false;
    if ($("hudRedactUidCheck")) $("hudRedactUidCheck").checked = hud.redact_uid_in_snapshots !== false;
    if ($("hudRedactPlayerCheck")) $("hudRedactPlayerCheck").checked = hud.redact_player_in_snapshots !== false;
    if ($("perfModeSelect")) $("perfModeSelect").value = hud.performance_mode || "balanced";
    if ($("autoQuitWindowCheck")) $("autoQuitWindowCheck").checked = hud.auto_quit_on_window_close !== false;
    if ($("pauseOnUnfocusedCheck") && typeof hud.pause_on_unfocused === "boolean") {
      $("pauseOnUnfocusedCheck").checked = hud.pause_on_unfocused;
    }
    if (typeof updatePrivacyRedactionPreview === "function") {
      updatePrivacyRedactionPreview();
    }
  }
  if (hud.resources && typeof updateResourceBadges === "function") {
    updateResourceBadges(hud.resources);
  }
  if (hud.recording && typeof applyRecordingStatus === "function") {
    applyRecordingStatus(hud.recording);
  }

  if (hud.window_target) updateLiveSessionStatusPill(hud.window_target);
  const db = hud.translation_db || {};
  const learning = hud.learning || {};
  if (Array.isArray(learning.known_words)) {
    state.knownWords = new Set(learning.known_words);
  }
  if (learning.seen_counts && typeof learning.seen_counts === "object") {
    state.seenCounts = learning.seen_counts;
  }
  if ($("feedLearningStats")) {
    const ocrFixes = Number(db.learned_ocr_count || 0);
    const overrides = Number(db.user_override_count || 0);
    const menus = Number(hud.menu_recall_count || 0);
    const anchors = Number((hud.scene_layout && hud.scene_layout.anchor_count) || 0);
    const known = Number(learning.known_count || state.knownWords.size || 0);
    $("feedLearningStats").textContent =
      `Learned: ${ocrFixes} OCR fixes · ${overrides} overrides · ${menus} menus · ${anchors} anchors · ${known} known`;
  }

  const freezeActive = state.feedFrozen || state.feedHoverFrozen || Boolean(state.editingOverrideKey);
  if (Array.isArray(hud.current_screen_lines)) state.currentScreenLines = hud.current_screen_lines;
  if (Array.isArray(hud.recent_live_lines)) state.liveFeed = hud.recent_live_lines;
  if (!freezeActive) {
    renderLiveFeed();
  } else {
    _updateFeedTabButtons();
    _updateFeedFreezePill();
  }

  const badge = $("hudDbStatusBadge");
  if (badge) {
    if (db.loaded) {
      badge.textContent = `${db.active_db} · ${Number(db.line_count || 0).toLocaleString()} lines`;
    } else if (db.live_cache_count > 0) {
      badge.textContent = `Live cache: ${db.live_cache_count} lines`;
    } else {
      badge.textContent = "Not loaded";
    }
  }

  const tr = db.translator || {};
  if (syncTrForm) {
    if ($("trProviderSelect")) $("trProviderSelect").value = tr.provider || "none";
    if ($("trModelInput")) $("trModelInput").value = tr.model || "gemma3:4b";
    if ($("trBaseUrlInput")) $("trBaseUrlInput").value = tr.base_url || "http://127.0.0.1:11434/v1";
    if ($("trApiKeyInput")) {
      $("trApiKeyInput").value = "";
      $("trApiKeyInput").placeholder = tr.has_api_key ? "Saved (leave blank to keep)" : "Optional API key";
    }
  }
  if ($("trStatusText")) {
    $("trStatusText").textContent = tr.provider && tr.provider !== "none"
      ? `Active: ${tr.provider}${tr.has_api_key ? " (key set)" : ""}`
      : "Disabled";
  }
}

function renderProfileDropdowns() {
  const profileOpts = state.profiles
    .map(
      (p) =>
        `<option value="${escapeHtml(p.profile_name)}" ${
          p.profile_name === state.activeProfile ? "selected" : ""
        }>${escapeHtml(p.display_name)}</option>`
    )
    .join("");

  $("profileSelect").innerHTML = profileOpts;
  $("glossaryTargetProfile").innerHTML = profileOpts;

  const filterOpts =
    `<option value="all">All Profiles</option>` +
    state.profiles
      .map(
        (p) =>
          `<option value="${escapeHtml(p.profile_name)}">${escapeHtml(p.display_name)}</option>`
      )
      .join("");
  $("vocabProfileFilter").innerHTML = filterOpts;
  $("quizProfileFilter").innerHTML = filterOpts;
}

function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws/live`);
  state.ws = ws;

  ws.onopen = () => {
    $("liveStatusText").textContent = "Live";
    const lm = $("logsModal");
    if (lm && !lm.classList.contains("hidden")) {
      try { ws.send("logs:subscribe"); } catch (_) {}
    }
  };
  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "capture_update" && msg.payload) {
        if (
          msg.payload.source === "auto_watch" &&
          (state.liveFrozen || state.isHoveringReader)
        ) {
          state.pendingPayload = msg.payload;
          updatePauseLiveButton();
          return;
        }
        applyCapturePayload(msg.payload);
        apiJson("/api/hud/status").then((h) => {
          if (h) applyHudStatus(h);
        }).catch(() => {});
      } else if (msg.type === "hud_status" && msg.payload) {
        applyHudStatus(msg.payload);
      } else if (msg.type === "snapshot_saved" && msg.payload) {
        const fname = msg.payload.filename || "lexilens-snapshot.zip";
        showToast(`Saved redacted Bug Snapshot to logs/${fname}`, 4000);
      } else if (msg.type === "log_entry" && msg.payload) {
        if (typeof appendLiveLogEntry === "function") appendLiveLogEntry(msg.payload);
      } else if (msg.type === "recording_status" && msg.payload) {
        if (typeof applyRecordingStatus === "function") applyRecordingStatus(msg.payload);
      } else if (msg.type === "recording_saved" && msg.payload) {
        if (typeof applyRecordingStatus === "function") {
          applyRecordingStatus(msg.payload.status || { recording: false });
        }
        const rf = msg.payload.filename || "lexilens-session.zip";
        showToast(`Saved Flight Recorder session logs/${rf} (${msg.payload.keyframes || 0}f)`, 5000);
      }
    } catch (_) {}
  };
  ws.onclose = () => {
    $("liveStatusText").textContent = "Offline";
    setTimeout(connectWebSocket, 2500);
  };
}

// ---------------------------------------------------------------------------
// Capture, Full-Screen Multi-Region Map & Word Rendering
// ---------------------------------------------------------------------------

function applyCapturePayload(payload) {
  if (!payload) return;
  const ocr = payload.ocr || {};
  const blocks = payload.blocks || [];
  const primary = payload.analysis || {};
  const prevSentence = state.currentAnalysis?.sentence || "";

  state.pendingPayload = null;
  updatePauseLiveButton();
  state.screenBlocks = blocks;

  let targetIdx = Number(payload.primary_block_index ?? 0);
  if (Number.isNaN(targetIdx) || targetIdx < 0 || targetIdx >= blocks.length) {
    targetIdx = 0;
  }
  if (payload.source === "auto_watch" && prevSentence && blocks.length) {
    const matchIdx = blocks.findIndex(
      (b) =>
        b.sentence === prevSentence ||
        b.sentence.includes(prevSentence) ||
        prevSentence.includes(b.sentence)
    );
    if (matchIdx !== -1) {
      targetIdx = matchIdx;
    }
  }
  state.selectedBlockIdx = targetIdx;

  const autoRevealAll = state.revealAll || state.handsFreeAutoReveal;
  blocks.forEach((b) => {
    if (autoRevealAll || (state.revealedSentenceText && state.revealedSentenceText === b.sentence)) {
      b.sentence_masked = false;
    }
    (b.tokens || []).forEach((t) => {
      if (autoRevealAll || (t.pos !== "punctuation" && state.revealedSurfaces.has(t.surface))) {
        t.masked = false;
      }
    });
  });

  if (payload.image_data_url) {
    $("screenPreviewImg").src = payload.image_data_url;
    $("toggleScreenMapBtn").classList.remove("hidden");
    $("screenMapPanel").classList.remove("hidden");
    renderScreenMap();
  }

  $("captureSourceBadge").textContent = payload.source || "captured";
  $("blockCountBadge").textContent = blocks.length
    ? `${blocks.length} screen text region${blocks.length === 1 ? "" : "s"}`
    : "";
  $("ocrEngineBadge").textContent = ocr.engine ? `OCR: ${ocr.engine}` : "Analyzed";

  const warnEl = $("ocrWarningBanner");
  if (ocr.warning) {
    warnEl.textContent = ocr.warning;
    warnEl.classList.remove("hidden");
  } else {
    warnEl.classList.add("hidden");
  }

  const chosen = blocks.length ? blocks[targetIdx] : primary;
  if (chosen.sentence) {
    $("sentenceInput").value = chosen.sentence;
  }
  renderAnalysis(chosen);

  if (state.autoTts && chosen.sentence && prevSentence !== chosen.sentence) {
    playTTS(chosen.sentence);
  }
}

function renderScreenMap() {
  const overlay = $("screenBoxOverlay");
  const listEl = $("screenBlocksList");
  overlay.innerHTML = "";
  listEl.innerHTML = "";

  const blocks = state.screenBlocks;
  if (!blocks.length) {
    listEl.innerHTML = `<div class="empty-state">No text boxes detected in this image.</div>`;
    return;
  }

  blocks.forEach((block, idx) => {
    const isActive = idx === state.selectedBlockIdx;
    const nb = block.norm_box;
    if (nb) {
      const boxEl = document.createElement("div");
      boxEl.className = `ocr-box-marker ${isActive ? "active" : ""}`;
      boxEl.style.left = `${nb.x * 100}%`;
      boxEl.style.top = `${nb.y * 100}%`;
      boxEl.style.width = `${nb.w * 100}%`;
      boxEl.style.height = `${nb.h * 100}%`;
      boxEl.title = `${block.sentence}`;
      boxEl.dataset.blockIdx = String(idx);
      overlay.appendChild(boxEl);
    }

    const row = document.createElement("div");
    row.className = `screen-block-item ${isActive ? "active" : ""}`;
    row.dataset.blockIdx = String(idx);
    const maskedClass = block.sentence_masked ? "masked" : "";
    row.innerHTML = `
      <div class="block-item-top">
        <span class="block-jp">${escapeHtml(block.sentence)}</span>
        <span class="block-zone">${escapeHtml(block.zone || "Screen")}</span>
      </div>
      <div class="block-romaji">${escapeHtml(block.sentence_romaji)}</div>
      <div class="block-translation ${maskedClass}">
        <span class="blur-target">${escapeHtml(block.sentence_translation)}</span>
      </div>
    `;
    listEl.appendChild(row);
  });
}

function selectScreenBlock(idx) {
  const block = state.screenBlocks[idx];
  if (!block) return;
  state.selectedBlockIdx = idx;
  $("sentenceInput").value = block.sentence;
  renderScreenMap();
  renderAnalysis(block);
}

async function analyzeCurrentText() {
  const text = $("sentenceInput").value.trim();
  const revealFlag = state.revealAll || state.handsFreeAutoReveal;
  try {
    const data = await apiJson("/api/analyze", {
      method: "POST",
      body: JSON.stringify({
        text,
        profile: state.activeProfile,
        reveal_all: revealFlag,
        language: "ja",
      }),
    });
    renderAnalysis(data);
  } catch (err) {
    showToast(`Analysis error: ${err.message}`);
  }
}

function renderAnalysis(analysis) {
  state.currentAnalysis = analysis;
  if (
    state.revealAll ||
    state.handsFreeAutoReveal ||
    (state.revealedSentenceText && state.revealedSentenceText === analysis.sentence)
  ) {
    analysis.sentence_masked = false;
  }
  const tokens = analysis.tokens || [];
  tokens.forEach((tok) => {
    if (tok.pos !== "punctuation" && state.revealedSurfaces.has(tok.surface)) {
      tok.masked = false;
    }
  });

  $("sentenceHiragana").textContent = analysis.sentence_hiragana || "—";
  $("sentenceRomaji").textContent = analysis.sentence_romaji || "—";
  $("sentenceTranslationText").textContent = analysis.sentence_translation || "—";

  const spkEl = $("speakerBadge");
  if (spkEl) {
    const spkJp = analysis.speaker || "";
    const spkEn = analysis.speaker_en || "";
    if (spkJp || spkEn) {
      spkEl.textContent = spkJp && spkEn && spkJp !== spkEn ? `${spkJp} · ${spkEn}` : (spkEn || spkJp);
      spkEl.classList.remove("hidden");
    } else {
      spkEl.classList.add("hidden");
    }
  }

  const srcBadge = $("translationSourceBadge");
  if (srcBadge) {
    const src = analysis.translation_source || "";
    if (src === "db" || src === "live" || src === "live_cache" || src === "gloss") {
      srcBadge.textContent = src === "live_cache" ? "LIVE" : src.toUpperCase();
      srcBadge.className = `source-pill src-${src === "live_cache" ? "live" : src}`;
      srcBadge.classList.remove("hidden");
    } else {
      srcBadge.classList.add("hidden");
    }
  }

  const transBox = $("sentenceTranslationBox");
  const isMasked = Boolean(analysis.sentence_masked);
  transBox.classList.toggle("masked", isMasked);
  $("translationMaskBadge").textContent = isMasked ? "Click to reveal" : "Click to hide";

  $("tokenCountText").textContent = `(${analysis.token_count || 0})`;

  const grid = $("tokensGrid");
  grid.innerHTML = "";

  tokens.forEach((tok, idx) => {
    if (tok.pos === "punctuation") return;

    const card = document.createElement("article");
    card.className = "token-card";
    card.style.setProperty("--pos-color", tok.pos_color || "#94a3b8");

    const showRuby = tok.reading && tok.reading !== tok.surface;
    const rubyHtml = showRuby
      ? `<ruby class="token-ruby">${escapeHtml(tok.surface)}<rt>${escapeHtml(tok.reading)}</rt></ruby>`
      : `<span class="token-ruby">${escapeHtml(tok.surface)}</span>`;

    let helperTip = "";
    if (tok.grammar_hint) {
      helperTip = `${tok.grammar_hint.role}: ${tok.grammar_hint.summary}`;
    } else if (tok.is_katakana_loanword && tok.katakana_origin) {
      helperTip = `Loanword origin: ${tok.katakana_origin}`;
    } else if (tok.base_form && tok.base_form !== tok.surface) {
      helperTip = `Dictionary form: ${tok.base_form}`;
    }

    const isSaved = state.savedKeys.has(vocabKey(tok.surface, state.activeProfile));
    const maskedClass = tok.masked ? "masked" : "";

    card.innerHTML = `
      <div class="token-body" data-card-idx="${idx}" title="Click card to reveal or hide meaning">
        <div class="token-top">
          ${rubyHtml}
          <span class="pos-tag">${escapeHtml(tok.pos)}</span>
        </div>
        <div class="token-romaji">${escapeHtml(tok.romaji)}</div>
        <div class="token-meaning-area ${maskedClass}">
          <span class="meaning-prompt">${tok.masked ? "Tap card to reveal" : "Meaning"}</span>
          <div class="meaning-text blur-target">${escapeHtml(tok.meaning)}</div>
          ${
            helperTip
              ? `<div class="token-tip ${tok.masked ? "hidden" : ""}">${escapeHtml(helperTip)}</div>`
              : ""
          }
        </div>
      </div>
      <div class="token-footer">
        <button class="btn btn-ghost btn-xs" data-tts-text="${escapeHtml(tok.surface)}" title="Pronounce">🔊</button>
        <button class="btn btn-ghost btn-xs ${isSaved ? "save-done" : ""}" data-vocab-idx="${idx}">
          ${isSaved ? "✓ Saved" : "★ Save"}
        </button>
        <button class="btn btn-ghost btn-xs" data-glossary-idx="${idx}" title="Customize in glossary">✎ Glossary</button>
      </div>
    `;
    grid.appendChild(card);
  });
}

// ---------------------------------------------------------------------------
// TTS, Upload, Clipboard Paste & Full-Screen Capture
// ---------------------------------------------------------------------------

function playTTS(text) {
  const cleaned = (text || "").trim();
  if (!cleaned) return;
  const audio = $("ttsAudioPlayer");
  audio.src = `/api/tts?text=${encodeURIComponent(cleaned)}&lang=ja`;
  audio.play().catch(() => {
    showToast("Click 🔊 again to allow audio playback.");
  });
}

async function uploadImageFile(file, source = "upload") {
  const form = new FormData();
  form.append("file", file);
  form.append("profile", state.activeProfile);
  form.append("reveal_all", String(state.revealAll || state.handsFreeAutoReveal));
  form.append("source", source);

  try {
    showToast("Detecting and reading screen text...");
    const res = await fetch("/api/ocr/upload", { method: "POST", body: form });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const payload = await res.json();
    applyCapturePayload(payload);
  } catch (err) {
    showToast(`OCR failed: ${err.message}`);
  }
}

async function runSimulatorPreset(preset) {
  try {
    showToast("Capturing full-screen sample...");
    const payload = await apiJson("/api/capture/simulate", {
      method: "POST",
      body: JSON.stringify({
        preset,
        profile: state.activeProfile,
        reveal_all: state.revealAll || state.handsFreeAutoReveal,
      }),
    });
    applyCapturePayload(payload);
  } catch (err) {
    showToast(`Simulation error: ${err.message}`);
  }
}

function updateAutoWatchButton() {
  const btn = $("autoWatchBtn");
  btn.setAttribute("aria-pressed", String(state.autoWatch));
  $("autoWatchLabel").textContent = state.autoWatch ? "ON" : "OFF";
  updatePauseLiveButton();
}

function updatePauseLiveButton() {
  const pauseBtn = $("pauseLiveBtn");
  if (!pauseBtn) return;
  pauseBtn.classList.toggle("hidden", !state.autoWatch && !state.liveFrozen && !state.pendingPayload);
  if (state.liveFrozen) {
    pauseBtn.textContent = state.pendingPayload ? "▶ Resume (Update Ready)" : "▶ Resume";
    pauseBtn.classList.add("is-frozen");
  } else if (state.pendingPayload) {
    pauseBtn.textContent = "▶ Apply Update";
    pauseBtn.classList.add("is-frozen");
  } else {
    pauseBtn.textContent = "⏸ Freeze";
    pauseBtn.classList.remove("is-frozen");
  }
}

// ---------------------------------------------------------------------------
// Glossary & Saved Words
// ---------------------------------------------------------------------------

function openAddGlossaryModal(prefill = {}) {
  $("glossaryTargetProfile").value = state.activeProfile;
  $("glossarySurface").value = prefill.surface || "";
  $("glossaryReading").value = prefill.reading || "";
  $("glossaryRomaji").value = prefill.romaji || "";
  $("glossaryMeaning").value =
    prefill.meaning && prefill.meaning !== "No dictionary definition found"
      ? prefill.meaning
      : "";
  $("glossaryNotes").value = "";
  $("addGlossaryModal").classList.remove("hidden");
}

async function openManageTermsModal() {
  try {
    const data = await apiJson(`/api/glossaries/${encodeURIComponent(state.activeProfile)}`);
    $("manageTermsTitle").textContent = `${data.display_name} Terms`;
    const listEl = $("manageTermsList");
    const entries = Object.entries(data.terms || {});
    if (!entries.length) {
      listEl.innerHTML = `<div class="empty-state">No custom terms in this profile yet.</div>`;
    } else {
      listEl.innerHTML = entries
        .map(
          ([surface, meta]) => `
          <div class="term-row">
            <div>
              <strong>${escapeHtml(surface)}</strong>
              <span class="muted">(${escapeHtml(meta.reading)})</span>
              <div>${escapeHtml(meta.meaning)}</div>
            </div>
            <button class="btn btn-ghost btn-xs delete-term-btn" data-surface="${escapeHtml(surface)}">Delete</button>
          </div>`
        )
        .join("");
    }
    $("manageTermsModal").classList.remove("hidden");
  } catch (err) {
    showToast(`Failed to load terms: ${err.message}`);
  }
}

async function saveTokenToVocab(tok, btnEl) {
  const sentence = state.currentAnalysis?.sentence || $("sentenceInput").value.trim();
  try {
    await apiJson("/api/vocab", {
      method: "POST",
      body: JSON.stringify({
        surface: tok.surface,
        base_form: tok.base_form,
        reading: tok.reading,
        romaji: tok.romaji,
        meaning: tok.meaning,
        pos: tok.pos,
        source_sentence: sentence,
        game_profile: state.activeProfile,
      }),
    });
    state.savedKeys.add(vocabKey(tok.surface, state.activeProfile));
    if (btnEl) {
      btnEl.textContent = "✓ Saved";
      btnEl.classList.add("save-done");
    }
    showToast(`Saved "${tok.surface}"`);
    await refreshVocab();
  } catch (err) {
    showToast(`Save failed: ${err.message}`);
  }
}

async function refreshVocab() {
  const profile = $("vocabProfileFilter").value || "all";
  const search = $("vocabSearchInput").value.trim();
  try {
    const data = await apiJson(
      `/api/vocab?profile=${encodeURIComponent(profile)}&search=${encodeURIComponent(search)}`
    );
    state.vocabItems = data.items || [];
    if (profile === "all" && !search) {
      state.savedKeys = new Set(
        state.vocabItems.map((item) => vocabKey(item.surface, item.game_profile))
      );
      $("vocabCountBadge").textContent = String(state.vocabItems.length);
    }
    renderVocabTable();
  } catch (err) {
    showToast(`Vocab load error: ${err.message}`);
  }
}

function renderVocabTable() {
  const tbody = $("vocabTableBody");
  const empty = $("vocabEmptyState");
  if (!state.vocabItems.length) {
    tbody.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  tbody.innerHTML = state.vocabItems
    .map(
      (item) => `
      <tr>
        <td>
          <strong>${escapeHtml(item.surface)}</strong>
          <div class="muted">${escapeHtml(item.reading)} · ${escapeHtml(item.romaji)}</div>
        </td>
        <td>${escapeHtml(item.meaning)}</td>
        <td><span class="muted-tag">${escapeHtml(item.game_profile)}</span></td>
        <td class="muted">${escapeHtml(item.source_sentence || "—")}</td>
        <td>
          <button class="btn btn-ghost btn-xs" data-tts-text="${escapeHtml(item.surface)}">🔊</button>
          <button class="btn btn-ghost btn-xs delete-vocab-btn" data-vocab-id="${escapeHtml(item.id)}">✕</button>
        </td>
      </tr>`
    )
    .join("");
}

// ---------------------------------------------------------------------------
// SM-2 Quiz
// ---------------------------------------------------------------------------

async function loadQuizDeck() {
  const profile = $("quizProfileFilter").value || "all";
  const dueOnly = $("quizDueOnlyToggle").checked;
  try {
    const data = await apiJson(
      `/api/quiz/cards?profile=${encodeURIComponent(profile)}&due_only=${dueOnly}`
    );
    state.quizCards = data.cards || [];
    state.quizIndex = 0;
    renderQuizCard();
  } catch (err) {
    showToast(`Quiz load error: ${err.message}`);
  }
}

function renderQuizCard() {
  const total = state.quizCards.length;
  $("quizStatsText").textContent = `${total} card${total === 1 ? "" : "s"}`;

  if (!total) {
    $("quizEmptyState").classList.remove("hidden");
    $("quizCardContainer").classList.add("hidden");
    return;
  }

  if (state.quizIndex >= total) state.quizIndex = 0;
  const card = state.quizCards[state.quizIndex];

  $("quizEmptyState").classList.add("hidden");
  $("quizCardContainer").classList.remove("hidden");

  $("quizCardProfile").textContent = card.game_profile;
  $("quizCardProgress").textContent = `${state.quizIndex + 1} / ${total}`;
  $("quizWordSurface").textContent = card.surface;
  $("quizContextFront").textContent = card.source_sentence || "No source sentence recorded.";
  $("quizContextFront").classList.add("hidden");

  $("quizReading").textContent = card.reading;
  $("quizRomaji").textContent = card.romaji;
  $("quizMeaning").textContent = card.meaning;
  $("quizSentenceBack").textContent = card.source_sentence || "";

  const prev = card.preview_intervals || {};
  $("rateIntAgain").textContent = `(${prev.again || "Now"})`;
  $("rateIntHard").textContent = `(${prev.hard || "1d"})`;
  $("rateIntGood").textContent = `(${prev.good || "1d"})`;
  $("rateIntEasy").textContent = `(${prev.easy || "4d"})`;

  $("quizAnswerArea").classList.add("hidden");
  $("quizRateButtons").classList.add("hidden");
  $("quizFlipBtn").classList.remove("hidden");
}

async function submitQuizRating(quality) {
  const card = state.quizCards[state.quizIndex];
  if (!card) return;
  try {
    const res = await apiJson("/api/quiz/review", {
      method: "POST",
      body: JSON.stringify({ vocab_id: card.id, quality }),
    });
    showToast(`Next review in ${res.card.interval} day(s)`);
    state.quizIndex = (state.quizIndex + 1) % Math.max(1, state.quizCards.length);
    await loadQuizDeck();
    await refreshVocab();
  } catch (err) {
    showToast(`Quiz error: ${err.message}`);
  }
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------

function bindEvents() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("profileSelect").addEventListener("change", async (e) => {
    state.activeProfile = e.target.value;
    await apiJson("/api/profile/active", {
      method: "POST",
      body: JSON.stringify({ profile: state.activeProfile }),
    });
    await analyzeCurrentText();
    showToast(`Profile: ${state.activeProfile}`);
  });

  $("revealAllBtn").addEventListener("click", () => {
    state.revealAll = !state.revealAll;
    $("revealAllBtn").textContent = state.revealAll ? "Hide All" : "Reveal All";
    if (!state.revealAll) {
      state.revealedSurfaces.clear();
      state.revealedSentenceText = null;
    }
    state.screenBlocks.forEach((b) => {
      b.sentence_masked = !state.revealAll;
      (b.tokens || []).forEach((t) => {
        if (t.pos !== "punctuation") t.masked = !state.revealAll;
      });
    });
    if (state.screenBlocks.length) renderScreenMap();
    if (state.currentAnalysis) {
      state.currentAnalysis.sentence_masked = !state.revealAll;
      (state.currentAnalysis.tokens || []).forEach((t) => {
        if (t.pos !== "punctuation") t.masked = !state.revealAll;
      });
      renderAnalysis(state.currentAnalysis);
    }
  });

  if ($("handsFreeToggle")) {
    $("handsFreeToggle").checked = Boolean(state.handsFreeAutoReveal);
    $("handsFreeToggle").addEventListener("change", (e) => {
      state.handsFreeAutoReveal = e.target.checked;
      localStorage.setItem("lexilens_hands_free", state.handsFreeAutoReveal ? "1" : "0");
      if (state.handsFreeAutoReveal) {
        state.screenBlocks.forEach((b) => {
          b.sentence_masked = false;
          (b.tokens || []).forEach((t) => (t.masked = false));
        });
        if (state.screenBlocks.length) renderScreenMap();
        if (state.currentAnalysis) {
          state.currentAnalysis.sentence_masked = false;
          (state.currentAnalysis.tokens || []).forEach((t) => (t.masked = false));
          renderAnalysis(state.currentAnalysis);
        }
      }
    });
  }

  if ($("autoTtsToggle")) {
    $("autoTtsToggle").checked = Boolean(state.autoTts);
    $("autoTtsToggle").addEventListener("change", (e) => {
      state.autoTts = e.target.checked;
      localStorage.setItem("lexilens_auto_tts", state.autoTts ? "1" : "0");
    });
  }

  $("sentenceTranslationBox").addEventListener("click", () => {
    if (!state.currentAnalysis) return;
    state.currentAnalysis.sentence_masked = !state.currentAnalysis.sentence_masked;
    const isMasked = state.currentAnalysis.sentence_masked;
    if (isMasked) {
      if (state.revealedSentenceText === state.currentAnalysis.sentence) {
        state.revealedSentenceText = null;
      }
    } else {
      state.revealedSentenceText = state.currentAnalysis.sentence;
    }
    $("sentenceTranslationBox").classList.toggle("masked", isMasked);
    $("translationMaskBadge").textContent = isMasked ? "Click to reveal" : "Click to hide";
  });

  $("reanalyzeBtn").addEventListener("click", analyzeCurrentText);
  $("playSentenceTtsBtn").addEventListener("click", () => playTTS($("sentenceInput").value));

  $("addSelectionGlossaryBtn").addEventListener("click", () => {
    const ta = $("sentenceInput");
    const selected = ta.value.substring(ta.selectionStart, ta.selectionEnd).trim();
    openAddGlossaryModal({ surface: selected });
  });

  // Screen Map box & line selection
  $("screenBoxOverlay").addEventListener("click", (e) => {
    const marker = e.target.closest("[data-block-idx]");
    if (marker) selectScreenBlock(Number(marker.dataset.blockIdx));
  });
  $("screenBlocksList").addEventListener("click", (e) => {
    const row = e.target.closest("[data-block-idx]");
    if (row) selectScreenBlock(Number(row.dataset.blockIdx));
  });

  // Whole-card click reveals meaning + concise helper tip
  $("tokensGrid").addEventListener("click", (e) => {
    const ttsBtn = e.target.closest("[data-tts-text]");
    if (ttsBtn) {
      playTTS(ttsBtn.dataset.ttsText);
      return;
    }

    const vocabBtn = e.target.closest("[data-vocab-idx]");
    if (vocabBtn) {
      const idx = Number(vocabBtn.dataset.vocabIdx);
      const tok = state.currentAnalysis?.tokens?.[idx];
      if (tok) saveTokenToVocab(tok, vocabBtn);
      return;
    }

    const glossaryBtn = e.target.closest("[data-glossary-idx]");
    if (glossaryBtn) {
      const idx = Number(glossaryBtn.dataset.glossaryIdx);
      const tok = state.currentAnalysis?.tokens?.[idx];
      if (tok) openAddGlossaryModal(tok);
      return;
    }

    const cardBody = e.target.closest("[data-card-idx]");
    if (cardBody) {
      const idx = Number(cardBody.dataset.cardIdx);
      const tok = state.currentAnalysis?.tokens?.[idx];
      if (tok) {
        tok.masked = !tok.masked;
        if (tok.masked) {
          state.revealedSurfaces.delete(tok.surface);
        } else {
          state.revealedSurfaces.add(tok.surface);
        }
        const area = cardBody.querySelector(".token-meaning-area");
        area.classList.toggle("masked", tok.masked);
        area.querySelector(".meaning-prompt").textContent = tok.masked
          ? "Tap card to reveal"
          : "Meaning";
        const tip = area.querySelector(".token-tip");
        if (tip) tip.classList.toggle("hidden", tok.masked);
      }
    }
  });

  // Capture Strip Controls
  $("fullscreenBtn").addEventListener("click", async () => {
    try {
      const mon = Number($("regMonitor").value || 1);
      const payload = await apiJson(
        `/api/capture/fullscreen?monitor_index=${mon}&profile=${encodeURIComponent(state.activeProfile)}`,
        { method: "POST" }
      );
      applyCapturePayload(payload);
    } catch (err) {
      showToast(err.message, 3800);
    }
  });

  $("snipBtn").addEventListener("click", async () => {
    try {
      await apiJson("/api/capture/snip", { method: "POST" });
      showToast("Snipping overlay opened on Monitor 1");
    } catch (err) {
      showToast(err.message, 3800);
    }
  });

  $("recaptureBtn").addEventListener("click", async () => {
    try {
      const payload = await apiJson("/api/capture/recapture", { method: "POST" });
      applyCapturePayload(payload);
    } catch (err) {
      showToast(err.message, 3800);
    }
  });

  $("autoWatchBtn").addEventListener("click", async () => {
    try {
      const nextEnabled = !state.autoWatch;
      const res = await apiJson("/api/capture/autowatch", {
        method: "POST",
        body: JSON.stringify({
          enabled: nextEnabled,
          interval_sec: state.autoWatchInterval,
        }),
      });
      state.autoWatch = Boolean(res.auto_watch_enabled);
      if (!state.autoWatch) {
        state.liveFrozen = false;
        state.pendingPayload = null;
      }
      updateAutoWatchButton();
      if (res.warning) showToast(res.warning, 3800);
      else showToast(`Auto-Watch ${state.autoWatch ? "ON" : "OFF"}`);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("autoWatchIntervalSelect").addEventListener("change", async (e) => {
    state.autoWatchInterval = Number(e.target.value || 0.8);
    if ($("hudSpeedSelect")) {
      const match = Array.from($("hudSpeedSelect").options).find(
        (o) => Number(o.value) === state.autoWatchInterval
      );
      if (match) $("hudSpeedSelect").value = match.value;
    }
    if (state.autoWatch) {
      try {
        const res = await apiJson("/api/capture/autowatch", {
          method: "POST",
          body: JSON.stringify({
            enabled: true,
            interval_sec: state.autoWatchInterval,
          }),
        });
        state.autoWatch = Boolean(res.auto_watch_enabled);
        updateAutoWatchButton();
        showToast(`Auto-Watch speed: ${state.autoWatchInterval}s`);
      } catch (err) {
        showToast(err.message);
      }
    } else {
      try {
        await apiJson("/api/hud/overlay", {
          method: "POST",
          body: JSON.stringify({ auto_watch_interval: state.autoWatchInterval }),
        });
      } catch (_) {}
      showToast(`Auto-Watch speed set to ${state.autoWatchInterval}s`);
    }
  });

  $("pauseLiveBtn").addEventListener("click", () => {
    if (!state.liveFrozen && state.pendingPayload && !state.isHoveringReader) {
      const queued = state.pendingPayload;
      state.pendingPayload = null;
      applyCapturePayload(queued);
      return;
    }
    state.liveFrozen = !state.liveFrozen;
    if (!state.liveFrozen && state.pendingPayload) {
      const queued = state.pendingPayload;
      state.pendingPayload = null;
      applyCapturePayload(queued);
      showToast("Live updates resumed");
    } else {
      updatePauseLiveButton();
      showToast(state.liveFrozen ? "Live updates frozen while reading" : "Live updates resumed");
    }
  });

  document.querySelectorAll(".hero-card, .words-section").forEach((el) => {
    el.addEventListener("mouseenter", () => {
      state.isHoveringReader = true;
      if (state.hoverReleaseTimer) {
        clearTimeout(state.hoverReleaseTimer);
        state.hoverReleaseTimer = null;
      }
    });
    el.addEventListener("mouseleave", () => {
      state.isHoveringReader = false;
      if (!state.liveFrozen && state.pendingPayload) {
        if (state.hoverReleaseTimer) clearTimeout(state.hoverReleaseTimer);
        state.hoverReleaseTimer = setTimeout(() => {
          state.hoverReleaseTimer = null;
          if (!state.isHoveringReader && !state.liveFrozen && state.pendingPayload) {
            const queued = state.pendingPayload;
            state.pendingPayload = null;
            applyCapturePayload(queued);
            showToast("Applied queued screen update", 1600);
          }
        }, 600);
      }
    });
  });

  $("toggleScreenMapBtn").addEventListener("click", () => {
    $("screenMapPanel").classList.toggle("hidden");
  });

  $("toggleRegionBtn").addEventListener("click", () => {
    $("regionCalibrator").classList.toggle("hidden");
  });

  $("saveRegionBtn").addEventListener("click", async () => {
    try {
      await apiJson("/api/capture/region", {
        method: "POST",
        body: JSON.stringify({
          left: Number($("regLeft").value),
          top: Number($("regTop").value),
          width: Number($("regWidth").value),
          height: Number($("regHeight").value),
          monitor_index: Number($("regMonitor").value || 1),
        }),
      });
      showToast("Region saved");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.querySelectorAll(".sim-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => runSimulatorPreset(btn.dataset.preset));
  });

  // Upload, Global Drag-and-Drop & Global Ctrl+V Paste
  $("browseFileBtn").addEventListener("click", () => $("imageFileInput").click());
  $("imageFileInput").addEventListener("change", (e) => {
    if (e.target.files?.[0]) uploadImageFile(e.target.files[0], "file_upload");
  });

  window.addEventListener("dragover", (e) => {
    e.preventDefault();
    document.body.classList.add("drag-over");
  });
  window.addEventListener("dragleave", (e) => {
    if (e.relatedTarget === null) document.body.classList.remove("drag-over");
  });
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    document.body.classList.remove("drag-over");
    const file = e.dataTransfer?.files?.[0];
    if (file) uploadImageFile(file, "drag_drop");
  });

  window.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items || [];
    for (const item of items) {
      if (item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (blob) {
          e.preventDefault();
          uploadImageFile(blob, "clipboard_paste");
          return;
        }
      }
    }
  });

  // Modals
  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.close;
      $(targetId).classList.add("hidden");
      if (targetId === "logsModal" && typeof setLogsSubscription === "function") {
        setLogsSubscription(false);
      }
    });
  });

  $("newProfileBtn").addEventListener("click", () => {
    $("newProfileForm").reset();
    $("newProfileModal").classList.remove("hidden");
  });

  $("newProfileForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const created = await apiJson("/api/glossaries", {
        method: "POST",
        body: JSON.stringify({
          profile_name: $("newProfileSlug").value.trim(),
          display_name: $("newProfileDisplay").value.trim(),
          description: $("newProfileDesc").value.trim(),
        }),
      });
      $("newProfileModal").classList.add("hidden");
      state.activeProfile = created.profile_name;
      await loadStatus();
      await analyzeCurrentText();
      showToast(`Created profile "${created.display_name}"`);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("addGlossaryForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const target = $("glossaryTargetProfile").value || state.activeProfile;
    try {
      await apiJson(`/api/glossaries/${encodeURIComponent(target)}/terms`, {
        method: "POST",
        body: JSON.stringify({
          surface: $("glossarySurface").value.trim(),
          reading: $("glossaryReading").value.trim(),
          romaji: $("glossaryRomaji").value.trim(),
          meaning: $("glossaryMeaning").value.trim(),
          notes: $("glossaryNotes").value.trim(),
        }),
      });
      $("addGlossaryModal").classList.add("hidden");
      await loadStatus();
      await analyzeCurrentText();
      showToast(`Saved "${$("glossarySurface").value.trim()}" to glossary`);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("manageGlossaryBtn").addEventListener("click", openManageTermsModal);
  $("manageTermsList").addEventListener("click", async (e) => {
    const delBtn = e.target.closest(".delete-term-btn");
    if (!delBtn) return;
    await apiJson(
      `/api/glossaries/${encodeURIComponent(state.activeProfile)}/terms/${encodeURIComponent(delBtn.dataset.surface)}`,
      { method: "DELETE" }
    );
    await openManageTermsModal();
    await loadStatus();
    await analyzeCurrentText();
  });

  // Vocab Bank
  $("vocabProfileFilter").addEventListener("change", refreshVocab);
  $("vocabSearchInput").addEventListener("input", refreshVocab);
  $("exportAnkiBtn").addEventListener("click", () => {
    const profile = $("vocabProfileFilter").value || "all";
    window.location.href = `/api/vocab/export-anki?profile=${encodeURIComponent(profile)}`;
  });

  $("vocabTableBody").addEventListener("click", async (e) => {
    const ttsBtn = e.target.closest("[data-tts-text]");
    if (ttsBtn) {
      playTTS(ttsBtn.dataset.ttsText);
      return;
    }
    const delBtn = e.target.closest(".delete-vocab-btn");
    if (delBtn) {
      await apiJson(`/api/vocab/${encodeURIComponent(delBtn.dataset.vocabId)}`, {
        method: "DELETE",
      });
      await refreshVocab();
      await analyzeCurrentText();
    }
  });

  // Quiz
  $("quizProfileFilter").addEventListener("change", loadQuizDeck);
  $("quizDueOnlyToggle").addEventListener("change", loadQuizDeck);
  $("quizAudioBtn").addEventListener("click", () => {
    const card = state.quizCards[state.quizIndex];
    if (card) playTTS(card.surface);
  });
  $("quizToggleContextBtn").addEventListener("click", () => {
    $("quizContextFront").classList.toggle("hidden");
  });
  $("quizFlipBtn").addEventListener("click", () => {
    $("quizAnswerArea").classList.remove("hidden");
    $("quizRateButtons").classList.remove("hidden");
    $("quizFlipBtn").classList.add("hidden");
  });
  $("quizRateButtons").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-quality]");
    if (btn) submitQuizRating(Number(btn.dataset.quality));
  });

  // Logs & Live Console modal
  const liveConsoleState = {
    entries: [],
    filter: "ALL",
    search: "",
    paused: false,
    activePanel: "live",
  };

  function setLogsSubscription(subscribed) {
    try {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(subscribed ? "logs:subscribe" : "logs:unsubscribe");
      }
    } catch (_) {}
  }

  function renderLiveConsole() {
    const box = $("liveConsoleOutput");
    if (!box) return;
    const q = liveConsoleState.search.trim().toLowerCase();
    const filtered = liveConsoleState.entries.filter((e) => {
      if (liveConsoleState.filter !== "ALL" && e.level !== liveConsoleState.filter) return false;
      if (q && !`${e.ts} ${e.level} ${e.logger} ${e.message}`.toLowerCase().includes(q)) return false;
      return true;
    });
    box.innerHTML = "";
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "log-row";
      empty.style.color = "#8b95a6";
      empty.textContent = "No log entries match the current filter.";
      box.appendChild(empty);
      return;
    }
    const frag = document.createDocumentFragment();
    filtered.forEach((e) => {
      const row = document.createElement("div");
      row.className = `log-row lvl-${e.level || "INFO"}`;
      const tsSpan = document.createElement("span");
      tsSpan.className = "log-ts";
      tsSpan.textContent = e.ts || "";
      const lvlSpan = document.createElement("span");
      lvlSpan.className = "log-lvl";
      lvlSpan.textContent = `[${e.level || "INFO"}]`;
      const srcSpan = document.createElement("span");
      srcSpan.className = "log-src";
      srcSpan.textContent = `${e.logger || "lexilens"}:`;
      const msgSpan = document.createElement("span");
      msgSpan.textContent = e.message || "";
      row.append(tsSpan, lvlSpan, srcSpan, msgSpan);
      frag.appendChild(row);
    });
    box.appendChild(frag);
    if (!liveConsoleState.paused) {
      box.scrollTop = box.scrollHeight;
    }
  }

  window.appendLiveLogEntry = function (entry) {
    if (!entry) return;
    liveConsoleState.entries.push(entry);
    if (liveConsoleState.entries.length > 400) {
      liveConsoleState.entries = liveConsoleState.entries.slice(-400);
    }
    const lm = $("logsModal");
    if (lm && !lm.classList.contains("hidden") && liveConsoleState.activePanel === "live" && !liveConsoleState.paused) {
      renderLiveConsole();
    }
  };
  const appendLiveLogEntry = window.appendLiveLogEntry;

  function switchLogPanel(panel) {
    liveConsoleState.activePanel = panel;
    document.querySelectorAll("[data-log-panel]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.logPanel === panel);
    });
    if ($("logPanelLive")) $("logPanelLive").classList.toggle("hidden", panel !== "live");
    if ($("logPanelRuntime")) $("logPanelRuntime").classList.toggle("hidden", panel !== "runtime");
    if ($("logPanelInstall")) $("logPanelInstall").classList.toggle("hidden", panel !== "install");
    if (panel === "live") renderLiveConsole();
  }

  async function loadLogsModal() {
    try {
      const [fileData, liveData] = await Promise.all([
        apiJson("/api/logs?lines=200"),
        apiJson("/api/logs/live?lines=250").catch(() => ({ entries: [] })),
      ]);
      $("runtimeLogPath").textContent = fileData.runtime_log_path || "logs/runtime.log";
      $("installLogPath").textContent = fileData.install_log_path || "logs/install.log";
      $("runtimeLogContent").textContent = fileData.runtime_log || "(empty)";
      $("installLogContent").textContent = fileData.install_log || "(empty)";
      $("runtimeLogContent").scrollTop = $("runtimeLogContent").scrollHeight;
      $("installLogContent").scrollTop = $("installLogContent").scrollHeight;
      if (liveData && Array.isArray(liveData.entries)) {
        liveConsoleState.entries = liveData.entries;
        renderLiveConsole();
      }
      if (liveData && liveData.resources && typeof updateResourceBadges === "function") {
        updateResourceBadges(liveData.resources);
      }
    } catch (err) {
      showToast(`Failed to read logs: ${err.message}`);
    }
  }

  async function openLogsModal(panel = "live") {
    $("logsModal").classList.remove("hidden");
    switchLogPanel(panel);
    setLogsSubscription(true);
    await loadLogsModal();
  }

  $("logsBtn").addEventListener("click", () => openLogsModal("live"));
  if ($("resourceMeterPill")) {
    $("resourceMeterPill").addEventListener("click", () => openLogsModal("live"));
  }

  document.querySelectorAll("[data-log-panel]").forEach((btn) => {
    btn.addEventListener("click", () => switchLogPanel(btn.dataset.logPanel));
  });

  document.querySelectorAll("[data-log-lvl]").forEach((btn) => {
    btn.addEventListener("click", () => {
      liveConsoleState.filter = btn.dataset.logLvl || "ALL";
      document.querySelectorAll("[data-log-lvl]").forEach((b) => {
        b.classList.toggle("active", b === btn);
      });
      renderLiveConsole();
    });
  });

  if ($("liveConsoleSearch")) {
    $("liveConsoleSearch").addEventListener("input", (e) => {
      liveConsoleState.search = e.target.value || "";
      renderLiveConsole();
    });
  }

  if ($("liveConsolePauseBtn")) {
    $("liveConsolePauseBtn").addEventListener("click", () => {
      liveConsoleState.paused = !liveConsoleState.paused;
      $("liveConsolePauseBtn").textContent = liveConsoleState.paused ? "Resume" : "Pause";
      if (!liveConsoleState.paused) renderLiveConsole();
    });
  }

  if ($("liveConsoleClearBtn")) {
    $("liveConsoleClearBtn").addEventListener("click", async () => {
      liveConsoleState.entries = [];
      renderLiveConsole();
      await apiJson("/api/logs/live/clear", { method: "POST" }).catch(() => {});
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key === "`") {
      e.preventDefault();
      const lm = $("logsModal");
      if (lm.classList.contains("hidden")) {
        openLogsModal("live");
      } else {
        lm.classList.add("hidden");
        setLogsSubscription(false);
      }
    } else if (e.key === "Escape") {
      const lm = $("logsModal");
      if (lm && !lm.classList.contains("hidden")) {
        lm.classList.add("hidden");
        setLogsSubscription(false);
      }
    }
  });

  $("refreshLogsBtn").addEventListener("click", loadLogsModal);

  $("copyLogsBtn").addEventListener("click", async () => {
    const rawText =
      `=== RUNTIME LOG (${$("runtimeLogPath").textContent}) ===\n` +
      `${$("runtimeLogContent").textContent}\n\n` +
      `=== INSTALL LOG (${$("installLogPath").textContent}) ===\n` +
      `${$("installLogContent").textContent}\n`;
    const text = redactTextForClipboard(rawText);
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copied redacted logs to clipboard");
    } catch (_) {
      showToast("Could not access clipboard");
    }
  });

  if ($("copyQuickReportBtn")) {
    $("copyQuickReportBtn").addEventListener("click", async () => {
      const btn = $("copyQuickReportBtn");
      btn.disabled = true;
      try {
        const data = await apiJson("/api/logs/summary");
        await navigator.clipboard.writeText(data.summary || "");
        showToast("Copied Quick Report — paste (Ctrl+V) straight into chat!");
      } catch (err) {
        showToast(`Quick report failed: ${err.message}`);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("exportLogsZipBtn")) {
    $("exportLogsZipBtn").addEventListener("click", () => {
      const link = document.createElement("a");
      link.href = `/api/logs/bundle?t=${Date.now()}`;
      link.download = "lexilens-diagnostics.zip";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      showToast("Downloading compact diagnostics .zip...");
    });
  }

  if ($("downloadBugSnapshotBtn")) {
    $("downloadBugSnapshotBtn").addEventListener("click", async () => {
      const btn = $("downloadBugSnapshotBtn");
      btn.disabled = true;
      try {
        const res = await fetch(`/api/logs/snapshot?t=${Date.now()}`);
        if (!res.ok) {
          let detail = `HTTP ${res.status}`;
          try {
            const errJson = await res.json();
            detail = errJson.detail || errJson.error || detail;
          } catch (_) {}
          showToast(`Bug Snapshot unavailable: ${detail}`);
          return;
        }
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = "lexilens-snapshot.zip";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        showToast("Downloaded Bug Snapshot (.zip) — attach it straight into chat!");
      } catch (err) {
        showToast(`Bug Snapshot failed: ${err.message}`);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("openLogsFolderBtn")) {
    $("openLogsFolderBtn").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/logs/open-folder", { method: "POST" });
        showToast(res.message || (res.opened ? "Opened logs folder" : "Logs folder path copied"));
      } catch (err) {
        showToast(`Could not open folder: ${err.message}`);
      }
    });
  }

  // HUD Overlay & Translation Database modal
  if ($("hudOverlayBtn")) {
    $("hudOverlayBtn").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/hud/overlay", {
          method: "POST",
          body: JSON.stringify({ enabled: !state.hudEnabled }),
        });
        applyHudStatus(res);
        showToast(res.overlay.enabled ? "Monitor 1 HUD Overlay ON (Alt+O)" : "HUD Overlay OFF");
      } catch (err) {
        showToast(`Overlay error: ${err.message}`);
      }
    });
  }

  if ($("liveSessionBtn")) {
    $("liveSessionBtn").addEventListener("click", async () => {
      try {
        const nextActive = !state.liveSessionActive;
        const speed = Number(($("hudSpeedSelect") && $("hudSpeedSelect").value) || 0.8);
        const res = await apiJson("/api/hud/live-session", {
          method: "POST",
          body: JSON.stringify({
            active: nextActive,
            interval_sec: speed,
            game_preset: $("hudPresetSelect") ? $("hudPresetSelect").value : undefined,
            scan_mode: $("hudScanModeSelect") ? $("hudScanModeSelect").value : undefined,
          }),
        });
        applyHudStatus(res);
        await refreshWindows();
        if (res.warning) {
          showToast(res.warning, 4200);
        } else {
          showToast(nextActive ? "Live Overlay started (Alt+O toggles overlay)" : "Live Overlay stopped");
        }
      } catch (err) {
        showToast(`Live session error: ${err.message}`);
      }
    });
  }

  if ($("refreshWindowsBtn")) {
    $("refreshWindowsBtn").addEventListener("click", async () => {
      await refreshWindows();
      showToast("Window list refreshed");
    });
  }

  if ($("windowTargetSelect")) {
    $("windowTargetSelect").addEventListener("change", async (e) => {
      const val = String(e.target.value || "auto");
      let payload = { mode: "auto" };
      if (val === "monitor") {
        payload = { mode: "monitor" };
      } else if (val.startsWith("win:")) {
        const hwnd = Number(val.slice(4));
        const matched = (state.openWindows || []).find((w) => Number(w.hwnd) === hwnd);
        payload = {
          mode: "manual",
          hwnd,
          title: matched ? matched.title : "",
          process_name: matched ? matched.process_name : "",
        };
      }
      try {
        const res = await apiJson("/api/hud/window", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        if (res.hud) applyHudStatus(res.hud);
        await refreshWindows();
        showToast(`Target: ${(res.target && res.target.label) || val}`);
      } catch (err) {
        showToast(`Window switch failed: ${err.message}`);
      }
    });
  }

  if ($("pauseOnUnfocusedCheck")) {
    $("pauseOnUnfocusedCheck").addEventListener("change", async (e) => {
      try {
        const res = await apiJson("/api/hud/window", {
          method: "POST",
          body: JSON.stringify({ pause_on_unfocused: Boolean(e.target.checked) }),
        });
        if (res.hud) applyHudStatus(res.hud);
      } catch (_) {}
    });
  }

  // v1.2.4 Live Feed controls & inline interactions
  if ($("feedTabNowBtn")) {
    $("feedTabNowBtn").addEventListener("click", () => {
      state.liveFeedTab = "now";
      state.expandedFeedKey = null;
      state.editingOverrideKey = null;
      renderLiveFeed();
    });
  }
  if ($("feedTabHistoryBtn")) {
    $("feedTabHistoryBtn").addEventListener("click", () => {
      state.liveFeedTab = "history";
      state.expandedFeedKey = null;
      state.editingOverrideKey = null;
      renderLiveFeed();
    });
  }
  if ($("feedRomajiCheck")) {
    $("feedRomajiCheck").checked = state.feedShowRomaji;
    $("feedRomajiCheck").addEventListener("change", (e) => {
      state.feedShowRomaji = Boolean(e.target.checked);
      localStorage.setItem("lexilens_feed_romaji", state.feedShowRomaji ? "1" : "0");
      renderLiveFeed();
    });
  }
  if ($("feedFuriganaCheck")) {
    $("feedFuriganaCheck").checked = state.feedShowFurigana;
    $("feedFuriganaCheck").addEventListener("change", (e) => {
      state.feedShowFurigana = Boolean(e.target.checked);
      localStorage.setItem("lexilens_feed_furigana", state.feedShowFurigana ? "1" : "0");
      renderLiveFeed();
    });
  }
  if ($("feedFreezePill")) {
    $("feedFreezePill").addEventListener("click", () => {
      state.feedFrozen = !state.feedFrozen;
      _updateFeedFreezePill();
      if (!state.feedFrozen) renderLiveFeed();
    });
  }

  function _activeFeedArray() {
    return state.liveFeedTab === "history" ? (state.liveFeed || []) : (state.currentScreenLines || []);
  }

  if ($("liveFeedList")) {
    $("liveFeedList").addEventListener("mouseenter", () => {
      state.feedHoverFrozen = true;
      _updateFeedFreezePill();
    });
    $("liveFeedList").addEventListener("mouseleave", () => {
      state.feedHoverFrozen = false;
      _updateFeedFreezePill();
      if (!state.feedFrozen && !state.editingOverrideKey) renderLiveFeed();
    });

    $("liveFeedList").addEventListener("click", async (e) => {
      const ttsBtn = e.target.closest(".feed-tts-btn");
      if (ttsBtn) {
        playTTS(ttsBtn.dataset.ttsText);
        return;
      }

      const studyBtn = e.target.closest(".study-line-btn");
      if (studyBtn) {
        const item = _activeFeedArray()[Number(studyBtn.dataset.feedIdx)];
        if (!item) return;
        $("sentenceInput").value = item.sentence || "";
        if (item.block && Array.isArray(item.block.tokens)) {
          renderAnalysis(item.block);
        } else {
          await analyzeCurrentText();
        }
        switchTab("capture");
        return;
      }

      const fixBtn = e.target.closest(".feed-fix-btn");
      if (fixBtn) {
        const item = _activeFeedArray()[Number(fixBtn.dataset.feedIdx)];
        if (!item) return;
        state.editingOverrideKey = state.editingOverrideKey === item.sentence ? null : item.sentence;
        renderLiveFeed();
        return;
      }

      if (e.target.closest(".feed-override-cancel-btn")) {
        state.editingOverrideKey = null;
        renderLiveFeed();
        return;
      }

      const delOvBtn = e.target.closest(".feed-override-del-btn");
      if (delOvBtn) {
        const item = _activeFeedArray()[Number(delOvBtn.dataset.feedIdx)];
        if (!item) return;
        try {
          const res = await apiJson("/api/hud/override", {
            method: "POST",
            body: JSON.stringify({ source_text: item.sentence, delete: true }),
          });
          state.editingOverrideKey = null;
          if (res.hud) applyHudStatus(res.hud);
          showToast("Reset to default DB translation");
        } catch (err) {
          showToast(`Reset failed: ${err.message}`);
        }
        return;
      }

      const chipBtn = e.target.closest(".feed-tok-chip");
      if (chipBtn) {
        state.selectedFeedTokenIdx = Number(chipBtn.dataset.tokIdx || 0);
        renderLiveFeed();
        return;
      }

      const saveWordBtn = e.target.closest(".feed-save-word-btn");
      if (saveWordBtn) {
        const item = _activeFeedArray()[Number(saveWordBtn.dataset.feedIdx)];
        if (!item) return;
        const rawToks = Array.isArray(item.tokens) ? item.tokens : [];
        const filtered = rawToks.filter((t) => String(t.pos || "").toLowerCase() !== "punctuation");
        const tok = (filtered.length ? filtered : rawToks)[Number(saveWordBtn.dataset.tokIdx || 0)];
        if (!tok) return;
        try {
          await apiJson("/api/vocab", {
            method: "POST",
            body: JSON.stringify({
              surface: tok.surface || "",
              base_form: tok.base_form || tok.surface || "",
              reading: tok.reading || "",
              romaji: tok.romaji || "",
              meaning: tok.meaning || "",
              pos: tok.pos || "other",
              source_sentence: item.sentence || "",
              game_profile: state.activeProfile,
              language: "ja",
            }),
          });
          state.savedKeys.add(vocabKey(tok.surface, state.activeProfile));
          renderLiveFeed();
          showToast(`Saved "${tok.surface}" to Vocab Bank`);
        } catch (err) {
          showToast(`Save failed: ${err.message}`);
        }
        return;
      }

      const knownBtn = e.target.closest(".feed-known-word-btn");
      if (knownBtn) {
        const word = knownBtn.dataset.word || "";
        const markKnown = knownBtn.dataset.known === "1";
        if (!word) return;
        try {
          const summary = await apiJson("/api/learning/known", {
            method: "POST",
            body: JSON.stringify({ word, known: markKnown }),
          });
          state.knownWords = new Set(summary.known_words || []);
          if (summary.seen_counts) state.seenCounts = summary.seen_counts;
          renderLiveFeed();
          showToast(markKnown ? `Marked "${word}" as known` : `Unmarked "${word}"`);
        } catch (err) {
          showToast(`Update failed: ${err.message}`);
        }
        return;
      }

      const expandEl = e.target.closest("[data-expand-idx]");
      if (expandEl) {
        const item = _activeFeedArray()[Number(expandEl.dataset.expandIdx)];
        if (!item) return;
        if (state.expandedFeedKey === item.sentence) {
          state.expandedFeedKey = null;
        } else {
          state.expandedFeedKey = item.sentence;
          state.selectedFeedTokenIdx = 0;
        }
        renderLiveFeed();
      }
    });

    $("liveFeedList").addEventListener("submit", async (e) => {
      const form = e.target.closest(".live-feed-override-form");
      if (!form) return;
      e.preventDefault();
      const item = _activeFeedArray()[Number(form.dataset.feedIdx)];
      if (!item) return;
      const input = form.querySelector(".feed-override-input");
      const val = input ? input.value.trim() : "";
      if (!val) {
        showToast("Enter a translation before saving");
        return;
      }
      try {
        const res = await apiJson("/api/hud/override", {
          method: "POST",
          body: JSON.stringify({ source_text: item.sentence, translation: val }),
        });
        state.editingOverrideKey = null;
        if (res.hud) applyHudStatus(res.hud);
        showToast("Saved personal translation override!");
      } catch (err) {
        showToast(`Save failed: ${err.message}`);
      }
    });
  }

  if ($("hudFontScaleRange")) {
    $("hudFontScaleRange").addEventListener("input", (e) => {
      const val = Number(e.target.value || 1.0);
      if ($("hudFontScaleVal")) $("hudFontScaleVal").textContent = `${Math.round(val * 100)}%`;
    });
  }

  if ($("hudOpacityRange")) {
    $("hudOpacityRange").addEventListener("input", (e) => {
      const val = Number(e.target.value || 0.9);
      if ($("hudOpacityVal")) $("hudOpacityVal").textContent = `${Math.round(val * 100)}%`;
    });
  }

  function closeUpdateModal() {
    state.updateModalBusy = false;
    if ($("updateModal")) $("updateModal").classList.add("hidden");
  }

  function showPendingRestartPill(ver) {
    state.pendingRestartVersion = ver;
    const pill = $("restartPendingBtn");
    if (pill) {
      pill.textContent = `⏳ Restart pending · v${ver}`;
      pill.classList.remove("hidden");
    }
    if ($("checkUpdateBtn")) $("checkUpdateBtn").classList.add("hidden");
  }

  function renderUpdateModal(step, payload = {}) {
    const modal = $("updateModal");
    const body = $("updateModalBody");
    if (!modal || !body) return;
    state.updateModalBusy = (step === "downloading" || step === "restarting" || step === "closed");
    modal.classList.remove("hidden");

    if (step === "confirm") {
      const cur = escapeHtml(payload.current_version || state.appVersion || "");
      const lat = escapeHtml(payload.latest_version || "");
      const notes = String(payload.notes_preview || "").trim();
      body.innerHTML = `
        <div class="modal-header" style="margin-bottom: 8px;">
          <div>
            <h3>Update Available</h3>
            <p class="update-modal-sub">LexiLens <code>v${cur}</code> → <code>v${lat}</code></p>
          </div>
          <button type="button" class="icon-close" data-upd-action="cancel">✕</button>
        </div>
        ${notes ? `<div class="update-notes-box">${escapeHtml(notes)}</div>` : ""}
        <div class="update-safe-box">
          ✓ Your database, saved words, overrides, learned memory, glossaries, logs &amp; Python runtime will <strong>NOT</strong> be touched.
        </div>
        <div class="update-modal-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-upd-action="cancel">Not Now</button>
          <button type="button" class="btn btn-primary btn-sm" data-upd-action="download">⬇ Download &amp; Install</button>
        </div>
      `;
      return;
    }

    if (step === "downloading") {
      const lat = escapeHtml(payload.latest_version || "");
      body.innerHTML = `
        <h3>Installing v${lat}…</h3>
        <p id="updDlMsg" class="update-modal-sub">Downloading release archive from GitHub…</p>
        <div class="update-progress-track">
          <div id="updDlBar" class="update-progress-bar" style="width: 28%;"></div>
        </div>
        <p class="update-modal-sub" style="font-family: monospace;">Preserving data/, glossaries/, logs/, .tools/</p>
      `;
      return;
    }

    if (step === "prompt") {
      const lat = escapeHtml(payload.latest_version || state.pendingRestartVersion || "");
      const count = Number(payload.updated_count || 0);
      const countTxt = count > 0 ? ` · ${count} files updated` : "";
      const warnMsg = payload.warning
        ? `<div class="update-warn-box">${escapeHtml(payload.warning)}</div>`
        : "";
      body.innerHTML = `
        <div class="update-badge-ok">✓ Update Complete${escapeHtml(countTxt)}</div>
        <h3>Restart LexiLens now to apply v${lat}?</h3>
        <p class="update-modal-sub">Your database, settings, and learned memory are safe. Choose how you'd like to apply the update:</p>
        ${warnMsg}
        <div class="update-choice-stack">
          <button type="button" class="update-choice-primary" data-upd-action="restart">
            <strong>🔄 Restart Now (Recommended)</strong>
            <span>Restarts server cleanly and reloads this window into v${lat}</span>
          </button>
          <div class="update-choice-grid">
            <button type="button" class="btn btn-secondary btn-sm" data-upd-action="close-app">⏻ Close App Now</button>
            <button type="button" class="btn btn-ghost btn-sm" data-upd-action="later">Later (Keep Playing)</button>
          </div>
        </div>
      `;
      return;
    }

    if (step === "restarting") {
      const lat = escapeHtml(payload.latest_version || "");
      body.innerHTML = `
        <div class="restart-head">
          <div class="restart-spinner"></div>
          <h3>Restarting LexiLens v${lat}…</h3>
        </div>
        <div class="restart-steps">
          <div id="rsStep1" class="restart-step done">✓ Stopping overlay &amp; Auto-Watch…</div>
          <div id="rsStep2" class="restart-step">○ Restarting server (exit code 42)…</div>
          <div id="rsStep3" class="restart-step">○ Waiting for v${lat} on local server…</div>
          <div id="rsStep4" class="restart-step">○ Reloading this window…</div>
        </div>
      `;
      return;
    }

    if (step === "closed") {
      const lat = escapeHtml(payload.latest_version || state.pendingRestartVersion || "");
      body.innerHTML = `
        <div class="update-closed-box">
          <div class="update-closed-icon">⏻</div>
          <h3>LexiLens Closed Safely</h3>
          <p class="update-modal-sub" style="margin-top: 6px;">
            The server and Monitor 1 overlay have stopped cleanly. Double-click <strong>Start-LexiLens.bat</strong> whenever you're ready to launch <strong>v${lat}</strong>!
          </p>
        </div>
      `;
    }
  }

  async function waitForRestartAndReload(targetVer) {
    const cleanTarget = String(targetVer || "").replace(/^v/i, "");
    const started = Date.now();
    let sawDisconnect = false;
    setTimeout(() => {
      if ($("rsStep2")) {
        $("rsStep2").classList.add("done");
        $("rsStep2").textContent = "✓ Restarting server (exit code 42)…";
      }
    }, 350);

    const poll = async () => {
      if (Date.now() - started > 35000) {
        renderUpdateModal("prompt", {
          latest_version: cleanTarget,
          updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
          warning: "Restart took longer than expected. Please close LexiLens and relaunch Start-LexiLens.bat.",
        });
        return;
      }
      try {
        const res = await fetch(`/api/status?_ts=${Date.now()}`, { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          const ver = String(data.version || "").replace(/^v/i, "");
          if (sawDisconnect || (cleanTarget && ver === cleanTarget)) {
            if ($("rsStep2")) {
              $("rsStep2").classList.add("done");
              $("rsStep2").textContent = "✓ Restarting server (exit code 42)…";
            }
            if ($("rsStep3")) {
              $("rsStep3").classList.add("done");
              $("rsStep3").textContent = `✓ v${ver || cleanTarget} responded (200 OK)!`;
            }
            if ($("rsStep4")) {
              $("rsStep4").classList.add("done");
              $("rsStep4").textContent = "✓ Reloading window now…";
            }
            setTimeout(() => {
              window.location.replace(`/?v=${encodeURIComponent(ver || cleanTarget || String(Date.now()))}`);
            }, 350);
            return;
          }
        }
      } catch (_) {
        sawDisconnect = true;
      }
      setTimeout(poll, 500);
    };
    setTimeout(poll, 700);
  }

  if ($("restartPendingBtn")) {
    $("restartPendingBtn").addEventListener("click", () => {
      renderUpdateModal("prompt", {
        latest_version: state.pendingRestartVersion,
        updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
      });
    });
  }

  if ($("updateModal")) {
    $("updateModal").addEventListener("click", (e) => {
      if (e.target === $("updateModal") && !state.updateModalBusy) {
        closeUpdateModal();
      }
    });
  }

  document.addEventListener("keydown", (e) => {
    if (
      e.key === "Escape" &&
      $("updateModal") &&
      !$("updateModal").classList.contains("hidden") &&
      !state.updateModalBusy
    ) {
      closeUpdateModal();
    }
  });

  if ($("updateModalBody")) {
    $("updateModalBody").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-upd-action]");
      if (!btn) return;
      const action = btn.dataset.updAction;

      if (action === "cancel") {
        closeUpdateModal();
        return;
      }

      if (action === "later") {
        const targetVer = (state.lastAppliedUpdate && state.lastAppliedUpdate.latest_version) || state.pendingRestartVersion || "";
        closeUpdateModal();
        if (targetVer) showPendingRestartPill(targetVer);
        showToast("Update ready — click 'Restart pending' anytime to apply.");
        return;
      }

      if (action === "download") {
        const info = state.latestUpdateInfo || {};
        renderUpdateModal("downloading", info);
        const progressTimer = setTimeout(() => {
          if ($("updDlBar")) $("updDlBar").style.width = "72%";
          if ($("updDlMsg")) $("updDlMsg").textContent = "Updating app code files safely…";
        }, 650);
        try {
          const applied = await apiJson("/api/app/update-apply", { method: "POST" });
          clearTimeout(progressTimer);
          if ($("updDlBar")) $("updDlBar").style.width = "100%";
          state.lastAppliedUpdate = applied;
          state.pendingRestartVersion = applied.latest_version || info.latest_version || "";
          setTimeout(() => renderUpdateModal("prompt", applied), 250);
        } catch (err) {
          clearTimeout(progressTimer);
          closeUpdateModal();
          showToast(`Update failed: ${err.message}`, 4800);
        }
        return;
      }

      if (action === "restart") {
        const targetVer = (state.lastAppliedUpdate && state.lastAppliedUpdate.latest_version) || state.pendingRestartVersion || "";
        try {
          const res = await apiJson("/api/app/restart", {
            method: "POST",
            body: JSON.stringify({ mode: "restart" }),
          });
          if (!res.supported) {
            renderUpdateModal("prompt", {
              latest_version: targetVer,
              updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
              warning: res.detail || "Auto-restart is unavailable here. Please close LexiLens and relaunch Start-LexiLens.bat.",
            });
            return;
          }
          renderUpdateModal("restarting", { latest_version: targetVer });
          waitForRestartAndReload(targetVer);
        } catch (err) {
          renderUpdateModal("prompt", {
            latest_version: targetVer,
            updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
            warning: `Restart request failed: ${err.message}`,
          });
        }
        return;
      }

      if (action === "close-app") {
        const targetVer = (state.lastAppliedUpdate && state.lastAppliedUpdate.latest_version) || state.pendingRestartVersion || "";
        try {
          const res = await apiJson("/api/app/restart", {
            method: "POST",
            body: JSON.stringify({ mode: "close" }),
          });
          if (!res.supported) {
            renderUpdateModal("prompt", {
              latest_version: targetVer,
              updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
              warning: res.detail || "Auto-close is unavailable here. Please close the LexiLens window manually.",
            });
            return;
          }
          renderUpdateModal("closed", { latest_version: targetVer });
          setTimeout(() => {
            try { window.close(); } catch (_) {}
          }, 450);
        } catch (err) {
          showToast(`Close request failed: ${err.message}`, 4200);
        }
      }
    });
  }

  if ($("checkUpdateBtn")) {
    $("checkUpdateBtn").addEventListener("click", async () => {
      if (state.pendingRestartVersion) {
        renderUpdateModal("prompt", {
          latest_version: state.pendingRestartVersion,
          updated_count: (state.lastAppliedUpdate && state.lastAppliedUpdate.updated_count) || 0,
        });
        return;
      }
      const btn = $("checkUpdateBtn");
      btn.disabled = true;
      try {
        const info = await apiJson("/api/app/update-check");
        if (info.error) {
          showToast(`Update check failed: ${info.error}`, 4200);
          return;
        }
        if (!info.update_available) {
          showToast(`LexiLens v${info.current_version} is up to date!`);
          return;
        }
        state.latestUpdateInfo = info;
        renderUpdateModal("confirm", info);
      } catch (err) {
        showToast(`Update check failed: ${err.message}`, 4500);
      } finally {
        btn.disabled = false;
      }
    });
  }

  let hudAutoSaveTimer = null;
  let autoSavedPillTimer = null;

  function flashAutoSavedPill(label = "Saved") {
    const pill = $("autoSavedPill");
    if (!pill) return;
    pill.textContent = label;
    pill.classList.remove("hidden");
    clearTimeout(autoSavedPillTimer);
    autoSavedPillTimer = setTimeout(() => pill.classList.add("hidden"), 1800);
  }

  function setHudSettingsDirty(dirty) {
    state.hudSettingsDirty = Boolean(dirty);
    if ($("saveHudSettingsBtn")) {
      $("saveHudSettingsBtn").textContent = state.hudSettingsDirty
        ? "Save Settings *"
        : "Save Settings";
    }
  }

  async function saveHudSettings(showFeedbackToast = false) {
    try {
      const speedVal = Number(($("hudSpeedSelect") && $("hudSpeedSelect").value) || 0.8);
      const res = await apiJson("/api/hud/overlay", {
        method: "POST",
        body: JSON.stringify({
          game_preset: $("hudPresetSelect") ? $("hudPresetSelect").value : "generic",
          scan_mode: $("hudScanModeSelect") ? $("hudScanModeSelect").value : "all",
          style: $("hudStyleSelect") ? $("hudStyleSelect").value : "dark_box",
          placement: $("hudPlacementSelect") ? $("hudPlacementSelect").value : "cover",
          opacity: $("hudOpacityRange") ? Number($("hudOpacityRange").value || 0.9) : 0.9,
          monitor_index: $("hudMonitorInput") ? Number($("hudMonitorInput").value || 1) : 1,
          font_scale: $("hudFontScaleRange") ? Number($("hudFontScaleRange").value || 1.0) : 1.0,
          auto_watch_interval: speedVal,
          player_name: $("hudPlayerNameInput") ? $("hudPlayerNameInput").value.trim() : "",
          show_speaker: $("hudShowSpeakerCheck") ? $("hudShowSpeakerCheck").checked : true,
          show_hud_covers: $("hudShowHudCoversCheck") ? $("hudShowHudCoversCheck").checked : true,
          overlay_db_only: $("hudDbOnlyCheck") ? $("hudDbOnlyCheck").checked : true,
          wait_for_dialogue_settle: $("hudWaitDialogueCheck") ? $("hudWaitDialogueCheck").checked : true,
          redact_uid_in_snapshots: $("hudRedactUidCheck") ? $("hudRedactUidCheck").checked : true,
          redact_player_in_snapshots: $("hudRedactPlayerCheck") ? $("hudRedactPlayerCheck").checked : true,
          performance_mode: $("perfModeSelect") ? $("perfModeSelect").value : "balanced",
          auto_quit_on_window_close: $("autoQuitWindowCheck") ? $("autoQuitWindowCheck").checked : true,
        }),
      });
      setHudSettingsDirty(false);
      applyHudStatus(res, { forceFormSync: false });
      flashAutoSavedPill("Saved");
      if (showFeedbackToast) showToast("Overlay & privacy settings saved");
    } catch (err) {
      showToast(`Save failed: ${err.message}`);
    }
  }

  function scheduleHudAutoSave() {
    setHudSettingsDirty(true);
    clearTimeout(hudAutoSaveTimer);
    hudAutoSaveTimer = setTimeout(() => {
      saveHudSettings(false);
    }, 280);
  }

  if ($("themeToggleBtn")) {
    $("themeToggleBtn").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      const next = cur === "dark" ? "light" : "dark";
      applyTheme(next);
      showToast(`Switched to ${next === "light" ? "Light" : "Dark"} theme`);
    });
  }

  if ($("quickSnapshotBtn")) {
    $("quickSnapshotBtn").addEventListener("click", () => {
      if ($("downloadBugSnapshotBtn")) {
        $("downloadBugSnapshotBtn").click();
      }
    });
  }

  // ----- v1.4.1: Resource Pill, Flight Recorder, Quit & Desktop Shortcut -----
  let recTimerHandle = null;
  let recStartedClientMs = 0;
  let recKeyframes = 0;
  let recActive = false;

  function formatRecTime(sec) {
    const s = Math.max(0, Math.floor(sec));
    const mm = String(Math.floor(s / 60)).padStart(2, "0");
    const ss = String(s % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function updateRecButtonText() {
    const btn = $("recordSessionBtn");
    const lbl = $("recordSessionLabel");
    if (!btn || !lbl) return;
    btn.classList.toggle("recording", recActive);
    btn.setAttribute("aria-pressed", String(recActive));
    if (recActive) {
      const elapsed = (Date.now() - recStartedClientMs) / 1000;
      lbl.textContent = `REC ${formatRecTime(elapsed)} · ${recKeyframes}f`;
    } else {
      lbl.textContent = "Record";
    }
  }

  window.updateResourceBadges = function (res) {
    if (!res) return;
    const cpu = Number(res.cpu_percent || 0).toFixed(1);
    const ram = Math.round(Number(res.ram_mb || 0));
    const label = `CPU ${cpu}% · ${ram} MB`;
    if ($("resourceMeterPill")) $("resourceMeterPill").textContent = label;
    if ($("consoleResourceBadge")) $("consoleResourceBadge").textContent = label;
    if ($("settingsResourceBadge")) $("settingsResourceBadge").textContent = label;
  };

  window.applyRecordingStatus = function (rec) {
    if (!rec) return;
    const wasActive = recActive;
    recActive = Boolean(rec.recording);
    recKeyframes = Number(rec.keyframes_count || 0);
    if (recActive) {
      const elapsedSec = Number(rec.elapsed_sec || 0);
      if (!wasActive) {
        recStartedClientMs = Date.now() - elapsedSec * 1000;
      }
      if (!recTimerHandle) {
        recTimerHandle = setInterval(updateRecButtonText, 1000);
      }
    } else if (recTimerHandle) {
      clearInterval(recTimerHandle);
      recTimerHandle = null;
    }
    updateRecButtonText();
  };

  if ($("recordSessionBtn")) {
    $("recordSessionBtn").addEventListener("click", async () => {
      const btn = $("recordSessionBtn");
      btn.disabled = true;
      try {
        if (!recActive) {
          const st = await apiJson("/api/recording/start", { method: "POST" });
          window.applyRecordingStatus(st);
          showToast("Recording started — play normally, then click Stop (or Alt+Shift+B)", 3800);
        } else {
          const res = await apiJson("/api/recording/stop", { method: "POST" });
          window.applyRecordingStatus(res.status || { recording: false });
          if (res.saved && res.download_url) {
            const link = document.createElement("a");
            link.href = res.download_url;
            link.download = res.filename || "lexilens-session.zip";
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            showToast(`Saved & downloading ${res.filename} (${res.keyframes || 0} keyframes, ${res.events || 0} events)`, 5000);
          } else {
            showToast(res.detail || "Recording stopped");
          }
        }
      } catch (err) {
        showToast(`Recording error: ${err.message}`);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("shrinkRecordingBtn")) {
    $("shrinkRecordingBtn").addEventListener("click", async () => {
      const btn = $("shrinkRecordingBtn");
      const origLabel = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Shrinking…";
      try {
        const res = await apiJson("/api/recording/shrink", {
          method: "POST",
          body: JSON.stringify({}),
        });
        if (res.ok && res.download_url) {
          const link = document.createElement("a");
          link.href = res.download_url;
          link.download = res.filename || "lexilens-session-slim.zip";
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          const beforeMb = (Number(res.original_bytes || 0) / (1024 * 1024)).toFixed(1);
          const afterMb = (Number(res.size_bytes || 0) / (1024 * 1024)).toFixed(1);
          showToast(
            `Shrunk recording: ${beforeMb} MB → ${afterMb} MB (-${res.saved_percent || 0}%)`,
            5500
          );
        } else {
          showToast(res.detail || "Could not shrink recording");
        }
      } catch (err) {
        showToast(`Shrink error: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = origLabel;
      }
    });
  }

  if ($("quitAppBtn")) {
    $("quitAppBtn").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/app/restart", {
          method: "POST",
          body: JSON.stringify({ mode: "close" }),
        });
        if (res && res.ok) {
          showToast("Shutting down LexiLens cleanly…", 2500);
          setTimeout(() => { try { window.close(); } catch (_) {} }, 350);
        } else {
          showToast((res && res.detail) || "Close the LexiLens console window to stop.");
        }
      } catch (err) {
        showToast(`Quit failed: ${err.message}`);
      }
    });
  }

  if ($("createShortcutBtn")) {
    $("createShortcutBtn").addEventListener("click", async () => {
      const btn = $("createShortcutBtn");
      btn.disabled = true;
      try {
        const res = await apiJson("/api/app/create-shortcut", {
          method: "POST",
          body: JSON.stringify({ location: "desktop" }),
        });
        if ($("shortcutStatusText")) {
          $("shortcutStatusText").textContent = res.message || (res.ok ? "Shortcut created!" : "Unavailable");
        }
        showToast(res.message || (res.ok ? "Desktop shortcut created" : "Could not create shortcut"));
      } catch (err) {
        showToast(`Shortcut error: ${err.message}`);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // Lightweight CPU/RAM meter poll (paused while tab is hidden)
  setInterval(() => {
    if (document.hidden) return;
    apiJson("/api/resources").then((r) => {
      if (r && window.updateResourceBadges) window.updateResourceBadges(r);
    }).catch(() => {});
  }, 2500);

  [
    "hudPresetSelect",
    "hudScanModeSelect",
    "hudStyleSelect",
    "hudPlacementSelect",
    "hudSpeedSelect",
    "hudFontScaleRange",
    "hudOpacityRange",
    "hudPlayerNameInput",
    "hudMonitorInput",
    "hudShowSpeakerCheck",
    "hudShowHudCoversCheck",
    "hudDbOnlyCheck",
    "hudWaitDialogueCheck",
    "hudRedactUidCheck",
    "hudRedactPlayerCheck",
    "perfModeSelect",
    "autoQuitWindowCheck",
  ].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("input", () => {
      if (id === "hudPlayerNameInput" || id === "hudRedactUidCheck" || id === "hudRedactPlayerCheck") {
        updatePrivacyRedactionPreview();
      }
      scheduleHudAutoSave();
    });
    el.addEventListener("change", () => {
      if (id === "hudPlayerNameInput" || id === "hudRedactUidCheck" || id === "hudRedactPlayerCheck") {
        updatePrivacyRedactionPreview();
      }
      scheduleHudAutoSave();
    });
  });

  ["trProviderSelect", "trModelInput", "trBaseUrlInput", "trApiKeyInput"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("input", () => { state.translatorSettingsDirty = true; });
    el.addEventListener("change", () => { state.translatorSettingsDirty = true; });
  });

  if ($("saveHudSettingsBtn")) {
    $("saveHudSettingsBtn").addEventListener("click", () => {
      clearTimeout(hudAutoSaveTimer);
      saveHudSettings(true);
    });
  }

  async function runDbSync(customUrl) {
    const btn = customUrl ? $("syncCustomDbBtn") : $("syncAzurDbBtn");
    if (btn) btn.disabled = true;
    showToast("Downloading & verifying translation database...", 4000);
    try {
      const res = await apiJson("/api/hud/db/sync", {
        method: "POST",
        body: JSON.stringify({ url: customUrl || null, game: "azur-promilia", lang: "en" }),
      });
      const st = await apiJson("/api/hud/status");
      applyHudStatus(st);
      showToast(`Loaded ${res.active_db} (${Number(res.line_count || 0).toLocaleString()} lines)`);
    } catch (err) {
      showToast(`DB download failed: ${err.message}`, 4500);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  if ($("syncAzurDbBtn")) {
    $("syncAzurDbBtn").addEventListener("click", () => runDbSync(""));
  }
  if ($("syncCustomDbBtn")) {
    $("syncCustomDbBtn").addEventListener("click", () => {
      const url = ($("customDbUrlInput").value || "").trim();
      if (!url) return showToast("Paste a Google Drive or .sqlite URL first");
      runDbSync(url);
    });
  }

  if ($("uploadDbBtn") && $("dbFileInput")) {
    $("uploadDbBtn").addEventListener("click", () => $("dbFileInput").click());
    $("dbFileInput").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("file", file);
      showToast("Verifying & importing SQLite database...");
      try {
        const res = await fetch("/api/hud/db/upload", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        const st = await apiJson("/api/hud/status");
        applyHudStatus(st);
        showToast(`Imported ${data.active_db} (${Number(data.line_count || 0).toLocaleString()} lines)`);
      } catch (err) {
        showToast(`Import failed: ${err.message}`, 4000);
      } finally {
        e.target.value = "";
      }
    });
  }

  if ($("importAzurGlossaryBtn")) {
    $("importAzurGlossaryBtn").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/hud/import-game-glossary", {
          method: "POST",
          body: JSON.stringify({ preset_id: "azur-promilia", activate: true }),
        });
        state.profiles = res.profiles || state.profiles;
        state.activeProfile = res.active_profile || state.activeProfile;
        renderProfileDropdowns();
        showToast(`Imported ${res.imported_count} Azur Promilia terms`);
        await analyzeCurrentText();
      } catch (err) {
        showToast(`Glossary import failed: ${err.message}`);
      }
    });
  }

  if ($("saveTranslatorBtn")) {
    $("saveTranslatorBtn").addEventListener("click", async () => {
      try {
        const keyVal = $("trApiKeyInput").value;
        const payload = {
          provider: $("trProviderSelect").value,
          model: $("trModelInput").value.trim() || "gemma3:4b",
          base_url: $("trBaseUrlInput").value.trim() || "http://127.0.0.1:11434/v1",
        };
        if (keyVal) payload.api_key = keyVal;
        const res = await apiJson("/api/hud/translator", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        state.translatorSettingsDirty = false;
        if (res.hud) applyHudStatus(res.hud, { forceFormSync: true });
        showToast("Live translator settings saved");
      } catch (err) {
        showToast(`Translator save failed: ${err.message}`);
      }
    });
  }
}

document.addEventListener("DOMContentLoaded", initApp);
