"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const state = {
  slug: null, story: null, meta: null, view: "recit", entityId: null, bibleItems: [],
  streaming: null, editTurn: null, editingSheet: false, jobsWereRunning: false,
};

const MODE_LABELS = { prologue: "Ouverture", direction: "Direction", passage: "Passage" };
const SETTING_LABELS = {
  title: "Titre", genre: "Genre", premise: "Prémisse", style_guide: "Guide de style et de ton",
  pov: "Point de vue", tense: "Temps du récit", scene_words: "Longueur des scènes (mots)",
  image_style: "Style d'image (prompt SDXL, en anglais)", negative_prompt: "Prompt négatif",
};
const LONG_FIELDS = new Set(["resume", "apparence", "description", "atmosphere", "etat", "notes", "enjeux", "resolution", "contenu", "voix",
  "premise", "style_guide", "image_style", "negative_prompt"]);
const HEADER_FIELDS = new Set(["nom", "alias", "role", "statut", "type", "certitude", "resume", "relations", "visuel", "importance"]);

// ------------------------------------------------------------------ utilitaires
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const paragraphs = (text) => esc(text).split(/\n\s*\n/).filter((p) => p.trim()).map((p) => `<p>${p.replace(/\n/g, "<br>")}</p>`).join("");
const inlineMd = (text) => paragraphs(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\*(.+?)\*/g, "<em>$1</em>");
const norm = (s) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const stars = (n) => "★".repeat(n) + "☆".repeat(5 - n);
const storyUrl = (path = "") => `/api/stories/${state.slug}${path}`;

function attitude(v) {
  const cls = v > 0 ? "pos" : v < 0 ? "neg" : "";
  const bar = v > 0 ? "▲".repeat(v) : v < 0 ? "▼".repeat(-v) : "=";
  return `<span class="att ${cls}">${bar} ${v > 0 ? "+" : ""}${v}</span>`;
}

function toast(message, isError = true) {
  const el = document.createElement("div");
  el.textContent = message;
  Object.assign(el.style, {
    position: "fixed", right: "20px", bottom: "20px", zIndex: 50, maxWidth: "420px", padding: "10px 14px",
    borderRadius: "8px", background: isError ? "var(--bad)" : "var(--good)", color: "#fff",
  });
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 6000);
}

async function api(path, options = {}) {
  const init = { ...options, headers: { "Content-Type": "application/json" } };
  if (init.body !== undefined && typeof init.body !== "string") init.body = JSON.stringify(init.body);
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* réponse non JSON */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json();
}

async function streamNdjson(path, body, onEvent, signal) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* réponse non JSON */ }
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, index).trim();
      buffer = buffer.slice(index + 1);
      if (line) onEvent(JSON.parse(line));
    }
  }
}

// ---------------------------------------------------------------- navigation
function showView(view) {
  state.view = view;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${view}`; });
  if (!state.slug) return;
  const renderers = { recit: renderTurns, bible: renderBible, timeline: renderTimeline, proposals: renderProposals,
    gallery: renderGallery, branches: renderBranches, memory: renderMemory, settings: renderSettings };
  renderers[view]().catch((e) => toast(e.message));
}

async function loadStories(select) {
  const stories = await api("/api/stories");
  const sel = $("#story-select");
  sel.innerHTML = stories.length
    ? stories.map((s) => `<option value="${s.slug}">${esc(s.title)} — ${s.depth} tour(s)</option>`).join("")
    : `<option value="">Aucune histoire</option>`;
  const wanted = select || localStorage.getItem("narrationbot.slug");
  const slug = stories.some((s) => s.slug === wanted) ? wanted : stories[0]?.slug;
  if (slug) await selectStory(slug);
  else $("#new-story").showModal();
}

async function selectStory(slug) {
  state.slug = slug;
  state.entityId = null;
  $("#story-select").value = slug;
  try { localStorage.setItem("narrationbot.slug", slug); } catch { /* stockage indisponible */ }
  await refreshStory();
  showView("recit");
  sessionStart(false);
}

async function refreshStory() {
  state.story = await api(storyUrl());
  setBadge(state.story.pending_proposals);
  const option = $("#story-select").selectedOptions[0];
  if (option) option.textContent = `${state.story.settings.title} — ${state.story.total_depth + 1} tour(s)`;
  if (state.view === "recit") await renderTurns();
}

function setBadge(n) {
  $("#badge").hidden = !n;
  $("#badge").textContent = n;
}

// --------------------------------------------------------------------- récit
async function renderTurns() {
  const { turns, head } = state.story;
  const box = $("#turns");
  if (!turns.length) {
    box.innerHTML = `<p class="muted">L'histoire n'a pas encore commencé. Décris la scène d'ouverture ci-dessous : protagoniste(s), lieu, situation.</p>`;
  } else {
    box.innerHTML = turns.map((t) => turnHtml(t, head)).join("");
  }
  $("#input").placeholder = turns.length ? "Que se passe-t-il ensuite ? (intention, action, réplique…)" : "Scène d'ouverture…";
  if (!state.streaming) window.scrollTo({ top: document.body.scrollHeight });
}

function turnHtml(t, head) {
  const pos = t.siblings.indexOf(t.id);
  const siblings = t.siblings.length > 1
    ? ` · <button class="ghost" data-act="sibling" data-to="${t.siblings[pos - 1] ?? ""}" ${pos === 0 ? "disabled" : ""}>‹</button>
        variante ${pos + 1}/${t.siblings.length}
        <button class="ghost" data-act="sibling" data-to="${t.siblings[pos + 1] ?? ""}" ${pos === t.siblings.length - 1 ? "disabled" : ""}>›</button>`
    : "";
  const images = t.images.map((img) =>
    `<img class="scene" src="/files/${state.slug}/images/${img.filename}" alt="${esc(img.caption)}" data-act="zoom"><div class="caption">${esc(img.caption)}</div>`).join("");
  const illus = t.meta.illustration || {};
  return `<article class="turn" data-id="${t.id}" data-depth="${t.depth}">
    <div class="turn-head">
      <span>Tour ${t.depth}</span> · <span>${MODE_LABELS[t.mode]}</span>${siblings}
      <span class="spacer"></span>
      ${t.id !== head ? `<button class="ghost" data-act="rewind" title="Revenir à ce point. La suite reste accessible dans Branches.">↶ Reprendre d'ici</button>` : ""}
      <button class="ghost" data-act="variant" title="Réécrire ce tour (nouvelle variante)">⟳ Variante</button>
      <button class="ghost" data-act="edit" title="Changer la direction de ce tour et le réécrire">✎</button>
      <button class="ghost" data-act="illustrate" title="Générer une illustration de ce tour">🎨</button>
      <button class="ghost" data-act="ctx" title="Mémoire injectée pour écrire ce tour">🧠</button>
    </div>
    ${t.user_text ? `<div class="direction ${t.mode === "passage" ? "passage" : ""}">${esc(t.user_text)}</div>` : ""}
    <div class="prose">${paragraphs(t.narrator_text)}</div>
    ${images}
    ${t.suggest_illustration ? `<div class="suggest">✦ Moment clé${illus.raison ? " : " + esc(illus.raison) : ""} <button class="small" data-act="illustrate">Illustrer</button></div>` : ""}
    ${t.meta.memoire_erreur ? `<div class="error">Mémoire non mise à jour : ${esc(t.meta.memoire_erreur)}</div>` : ""}
    <div class="ctx" hidden></div>
  </article>`;
}

function contextText(t) {
  const c = t.meta.context || {};
  const s = t.meta.stats || {};
  return [
    `Budget ≈ ${c.tokens_estimated ?? "?"} / ${c.budget ?? "?"} tokens estimés — Ollama : ${s.prompt_tokens ?? "?"} tokens lus, ${s.eval_tokens ?? "?"} écrits en ${s.total_s ?? "?"} s`,
    `Tours mot pour mot : ${(c.recent_turns || []).join(", ") || "—"}`,
    `Fiches : ${(c.entities || []).join(", ") || "—"}`,
    `Arcs : ${(c.arcs || []).join(", ") || "—"}`,
    `Événements : ${(c.events || []).length} · Résumés : ${(c.summaries || []).length} · Souvenirs sémantiques : ${(c.semantic || []).map((x) => `${x[0]}#${x[1]} (${x[2]})`).join(", ") || "—"}`,
    t.meta.memoire ? `Extraction : ${JSON.stringify(t.meta.memoire)}` : "Extraction : en attente",
  ].join("\n");
}

async function streamTurn(path, body, replaceFromDepth = null) {
  setComposerBusy(true);
  const controller = new AbortController();
  state.streaming = controller;
  if (replaceFromDepth !== null) {
    document.querySelectorAll("#turns .turn").forEach((el) => { if (Number(el.dataset.depth) >= replaceFromDepth) el.remove(); });
  }
  const card = document.createElement("article");
  card.className = "turn streaming";
  card.innerHTML = `<div class="turn-head"><span>Écriture…</span></div>
    ${body.text ? `<div class="direction">${esc(body.text)}</div>` : ""}<div class="prose"></div>`;
  $("#turns").appendChild(card);
  window.scrollTo({ top: document.body.scrollHeight });
  let text = "";
  try {
    await streamNdjson(path, body, (event) => {
      if (event.type === "token") {
        text += event.text;
        card.querySelector(".prose").innerHTML = paragraphs(text);
        window.scrollTo({ top: document.body.scrollHeight });
      } else if (event.type === "error") {
        throw new Error(event.message);
      }
    }, controller.signal);
  } catch (e) {
    if (e.name !== "AbortError") toast(e.message);
  } finally {
    state.streaming = null;
    setComposerBusy(false);
    await refreshStory();
  }
}

function setComposerBusy(busy) {
  $("#send").disabled = busy;
  $("#stop").hidden = !busy;
}

function setEditTurn(turn) {
  state.editTurn = turn;
  let banner = $("#edit-banner");
  if (!turn) { banner?.remove(); return; }
  if (!banner) {
    banner = document.createElement("div");
    banner.id = "edit-banner";
    banner.className = "composer-row";
    $("#composer").prepend(banner);
  }
  banner.innerHTML = `<span class="suggest">✎ Nouvelle direction pour le tour ${turn.depth} (une variante sera créée)</span>
    <button type="button" class="ghost small" id="cancel-edit">Annuler</button>`;
  $("#cancel-edit").onclick = () => { setEditTurn(null); $("#input").value = ""; };
  $("#input").value = turn.user_text;
  $("#input").focus();
}

async function onTurnsClick(ev) {
  const button = ev.target.closest("[data-act]");
  if (!button) return;
  const card = button.closest(".turn");
  const turn = state.story.turns.find((t) => t.id === Number(card?.dataset.id));
  const act = button.dataset.act;
  try {
    if (act === "zoom") {
      $("#lightbox-img").src = button.src;
      $("#lightbox").showModal();
    } else if (act === "rewind") {
      await api(storyUrl("/head"), { method: "POST", body: { turn_id: turn.id } });
      await refreshStory();
      toast(`Reprise au tour ${turn.depth}. La suite abandonnée reste dans Branches.`, false);
    } else if (act === "sibling" && button.dataset.to) {
      await api(storyUrl("/head"), { method: "POST", body: { turn_id: Number(button.dataset.to), descend: true } });
      await refreshStory();
    } else if (act === "variant") {
      await streamTurn(storyUrl("/regenerate"), { turn_id: turn.id }, turn.depth);
    } else if (act === "edit") {
      setEditTurn(turn);
    } else if (act === "illustrate") {
      button.disabled = true;
      button.textContent = "Rendu…";
      await api(storyUrl(`/turns/${turn.id}/illustrate`), { method: "POST" });
      await refreshStory();
    } else if (act === "ctx") {
      const box = card.querySelector(".ctx");
      box.textContent = contextText(turn);
      box.hidden = !box.hidden;
    }
  } catch (e) {
    toast(e.message);
    if (act === "illustrate") await refreshStory();
  }
}

async function onCompose(ev) {
  ev.preventDefault();
  if (state.streaming) return;
  const mode = $("#mode").value;
  const input = $("#input");
  const text = input.value.trim();
  if (mode === "ask") {
    if (!text) return;
    const card = document.createElement("article");
    card.className = "turn";
    card.innerHTML = `<div class="turn-head"><span>Hors récit (non enregistré)</span></div><div class="direction">${esc(text)}</div><div class="prose muted">Réflexion…</div>`;
    $("#turns").appendChild(card);
    input.value = "";
    setComposerBusy(true);
    try {
      const { answer } = await api(storyUrl("/ask"), { method: "POST", body: { question: text } });
      card.querySelector(".prose").innerHTML = inlineMd(answer);
    } catch (e) {
      card.querySelector(".prose").textContent = e.message;
    } finally {
      setComposerBusy(false);
    }
    return;
  }
  input.value = "";
  if (state.editTurn) {
    const turn = state.editTurn;
    setEditTurn(null);
    await streamTurn(storyUrl("/regenerate"), { turn_id: turn.id, text }, turn.depth);
  } else if (!state.story.turns.length) {
    await streamTurn(storyUrl("/turns"), { text: text || "Ouvre l'histoire à partir de la prémisse.", mode: "prologue" });
  } else {
    await streamTurn(storyUrl("/turns"), { text: text || "Poursuis naturellement la scène.", mode });
  }
}

async function sessionStart(force) {
  const box = $("#recap");
  if (!state.story?.turns.length) { box.hidden = true; return; }
  if (force) {
    box.hidden = false;
    box.innerHTML = `<h3>Précédemment…</h3><p class="muted">Rédaction du rappel à partir de la mémoire…</p>`;
  }
  try {
    const result = await api(storyUrl("/session"), { method: "POST", body: { force } });
    if (result.recap) {
      box.hidden = false;
      box.innerHTML = `<h3>Précédemment… <button type="button" class="ghost small" id="close-recap">×</button></h3>${inlineMd(result.recap)}`;
      $("#close-recap").onclick = () => { box.hidden = true; };
    } else if (force) {
      box.hidden = true;
    }
  } catch (e) {
    if (force) box.innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
}

// --------------------------------------------------------------------- bible
async function renderBible() {
  state.bibleItems = await api(storyUrl("/bible"));
  drawBibleList();
  if (state.entityId && state.bibleItems.some((e) => e.id === state.entityId)) await showEntity(state.entityId);
  else $("#sheet").innerHTML = `<p class="muted">Choisis une fiche.</p>`;
}

function drawBibleList() {
  const q = norm($("#bible-filter").value);
  const html = Object.entries(state.meta.kinds).map(([kind, label]) => {
    const items = state.bibleItems.filter((e) => e.kind === kind && (!q || norm(e.nom + " " + e.resume).includes(q)));
    if (!items.length) return "";
    return `<div class="kind-title">${label} (${items.length})</div>` + items.map((e) =>
      `<button class="entity-item ${e.id === state.entityId ? "active" : ""} ${e.statut === "mort" ? "dead" : ""}" data-id="${e.id}">
        ${esc(e.nom)}${e.role === "protagoniste" ? " ✦" : ""}<small>${esc(e.resume)}</small></button>`).join("");
  }).join("");
  $("#bible-items").innerHTML = html || `<p class="muted">La bible se remplit au fil des tours.</p>`;
}

async function showEntity(id) {
  const detail = await api(storyUrl(`/entities/${id}`));
  state.entityId = id;
  state.editingSheet = false;
  drawBibleList();
  $("#sheet").innerHTML = sheetView(detail);
  $("#sheet").dataset.kind = detail.entity.kind;
  state.currentEntity = detail.entity;
  if (window.matchMedia("(max-width: 760px)").matches) $("#sheet").scrollIntoView({ behavior: "smooth" });
}

function sheetView({ entity, history, events, images }) {
  const d = entity.data;
  const labels = state.meta.labels;
  const portrait = images.filter((i) => i.kind !== "scene").at(-1);
  const subtitle = [state.meta.kinds[entity.kind], d.role, d.statut, d.type, d.certitude, entity.kind === "arc" ? `importance ${d.importance}` : ""]
    .filter(Boolean).join(" — ");
  const body = Object.entries(state.meta.templates[entity.kind]).map(([key, def]) => {
    if (HEADER_FIELDS.has(key) || !d[key] || (Array.isArray(d[key]) && !d[key].length)) return "";
    const value = Array.isArray(def)
      ? `<div class="chips">${d[key].map((v) => `<span class="chip">${esc(v)}</span>`).join("")}</div>`
      : `<div>${paragraphs(d[key])}</div>`;
    return `<h2>${labels[key] || key}</h2>${value}`;
  }).join("");
  const relations = d.relations?.length
    ? `<h2>Relations</h2><table><tr><th>Avec</th><th>Nature</th><th>Attitude</th><th>Note</th></tr>
       ${d.relations.map((r) => `<tr><td>${esc(r.cible)}</td><td>${esc(r.nature)}</td><td>${attitude(r.attitude)}</td><td>${esc(r.note)}</td></tr>`).join("")}</table>`
    : "";
  const visual = d.visuel
    ? `<h2>Visuel (prompt image)</h2><code class="tags">${esc(d.visuel.tags || "(généré à la première illustration)")}</code>
       <div class="muted">seed ${d.visuel.seed}</div>`
    : "";
  const evs = events.length
    ? `<h2>Moments marquants</h2><ul>${events.map((e) => `<li><span class="stars">${stars(e.importance)}</span> Tour ${e.depth} — <strong>${esc(e.title)}</strong> : ${esc(e.description)}</li>`).join("")}</ul>`
    : "";
  const statusLabel = { accepted: "", proposed: "proposé", rejected: "refusé" };
  const hist = `<h2>Évolution</h2><ul class="history">${history.map((c) =>
    `<li>Tour ${c.depth} <span class="muted">(${c.source})</span>${statusLabel[c.status] ? `<span class="status-tag ${c.status}">${statusLabel[c.status]}</span>` : ""} :
     ${c.descriptions.map(esc).join(" ; ")}${c.note ? ` — <em>${esc(c.note)}</em>` : ""}</li>`).join("")}</ul>`;
  return `<div class="sheet-head">
      <div style="flex:1">
        <h1>${esc(d.nom)}</h1>
        ${d.alias?.length ? `<div class="muted">« ${d.alias.map(esc).join(" », « ")} »</div>` : ""}
        <div class="subtitle">${esc(subtitle)}</div>
        ${d.resume ? `<blockquote>${esc(d.resume)}</blockquote>` : ""}
        <div class="toolbar">
          <button class="ghost small" data-sheet="edit">Modifier</button>
          ${d.visuel ? `<button class="ghost small" data-sheet="portrait">🎨 ${entity.kind === "personnage" ? "Portrait" : "Illustration"}</button>` : ""}
          <button class="ghost small" data-sheet="discard" title="Retirer une fiche créée à tort">Retirer</button>
        </div>
      </div>
      ${portrait ? `<div class="portrait"><img src="/files/${state.slug}/images/${portrait.filename}" data-sheet="zoom" alt=""></div>` : ""}
    </div>
    ${body}${relations}${visual}${evs}${hist}`;
}

function sheetForm(kind, data, isNew) {
  const tpl = state.meta.templates[kind];
  const labels = state.meta.labels;
  const fields = Object.entries(tpl).map(([key, def]) => {
    const label = labels[key] || key;
    const value = data[key] ?? def;
    if (key === "relations") {
      const rows = value.map(relationRow).join("");
      return `<label>${label}</label><div id="rel-rows">${rows}</div>
        <button type="button" class="ghost small" data-form="add-rel">＋ Relation</button>`;
    }
    if (Array.isArray(def)) return `<label>${label} (une par ligne)<textarea name="${key}" rows="3">${esc(value.join("\n"))}</textarea></label>`;
    if (typeof def === "object") {
      return `<label>Visuel — tags SDXL (anglais)<textarea name="visuel.tags" rows="2">${esc(value.tags)}</textarea></label>
        <label>Seed des portraits<input name="visuel.seed" type="number" value="${value.seed}"></label>`;
    }
    const options = state.meta.enums[`${kind}.${key}`];
    if (options) return `<label>${label}<select name="${key}">${options.map((o) => `<option ${o === value ? "selected" : ""}>${o}</option>`).join("")}</select></label>`;
    if (typeof def === "number") return `<label>${label}<input name="${key}" type="number" min="1" max="5" value="${value}"></label>`;
    return LONG_FIELDS.has(key)
      ? `<label>${label}<textarea name="${key}" rows="2">${esc(value)}</textarea></label>`
      : `<label>${label}<input name="${key}" value="${esc(value)}" ${key === "nom" ? "required" : ""}></label>`;
  }).join("");
  return `<form class="form-grid" id="sheet-form" data-kind="${kind}" data-new="${isNew ? 1 : 0}">
    <h1>${isNew ? `Nouvelle fiche — ${state.meta.kinds[kind]}` : esc(data.nom)}</h1>
    ${fields}
    <label>Raison de la modification (visible dans l'évolution)<input name="__note" placeholder="ex. correction de la couleur des yeux"></label>
    <div class="actions"><button type="button" class="ghost" data-form="cancel">Annuler</button><button type="submit">Enregistrer</button></div>
  </form>`;
}

function relationRow(r = { cible: "", nature: "", attitude: 0, note: "" }) {
  return `<div class="rel-row">
    <input placeholder="Avec" data-rel="cible" value="${esc(r.cible)}">
    <input placeholder="Nature" data-rel="nature" value="${esc(r.nature)}">
    <input type="number" min="-3" max="3" data-rel="attitude" value="${r.attitude}">
    <input placeholder="Note" data-rel="note" value="${esc(r.note)}">
    <button type="button" class="ghost small" data-form="del-rel">×</button>
  </div>`;
}

function readSheetForm(form) {
  const kind = form.dataset.kind;
  const tpl = state.meta.templates[kind];
  const data = {};
  for (const [key, def] of Object.entries(tpl)) {
    if (key === "relations") {
      data.relations = [...form.querySelectorAll(".rel-row")].map((row) => ({
        cible: row.querySelector('[data-rel="cible"]').value.trim(),
        nature: row.querySelector('[data-rel="nature"]').value.trim(),
        attitude: Number(row.querySelector('[data-rel="attitude"]').value || 0),
        note: row.querySelector('[data-rel="note"]').value.trim(),
      })).filter((r) => r.cible);
    } else if (Array.isArray(def)) {
      data[key] = form.elements[key].value.split("\n").map((s) => s.trim()).filter(Boolean);
    } else if (typeof def === "object") {
      data.visuel = { tags: form.elements["visuel.tags"].value.trim(), seed: Number(form.elements["visuel.seed"].value || 0) };
    } else if (typeof def === "number") {
      data[key] = Number(form.elements[key].value);
    } else {
      data[key] = form.elements[key].value.trim();
    }
  }
  return { kind, data, note: form.elements.__note.value.trim() };
}

async function onSheetClick(ev) {
  const el = ev.target.closest("[data-sheet], [data-form]");
  if (!el) return;
  try {
    if (el.dataset.sheet === "edit") {
      state.editingSheet = true;
      $("#sheet").innerHTML = sheetForm(state.currentEntity.kind, state.currentEntity.data, false);
    } else if (el.dataset.sheet === "portrait") {
      el.disabled = true;
      el.textContent = "Rendu…";
      await api(storyUrl(`/entities/${state.entityId}/portrait`), { method: "POST" });
      await showEntity(state.entityId);
    } else if (el.dataset.sheet === "discard") {
      if (!confirm("Retirer cette fiche de la bible ? (son historique reste dans la base, mais elle disparaît de toutes les branches)")) return;
      await api(storyUrl(`/entities/${state.entityId}`), { method: "DELETE" });
      state.entityId = null;
      await renderBible();
    } else if (el.dataset.sheet === "zoom") {
      $("#lightbox-img").src = el.src;
      $("#lightbox").showModal();
    } else if (el.dataset.form === "add-rel") {
      $("#rel-rows").insertAdjacentHTML("beforeend", relationRow());
    } else if (el.dataset.form === "del-rel") {
      el.closest(".rel-row").remove();
    } else if (el.dataset.form === "cancel") {
      state.editingSheet = false;
      if (state.entityId) await showEntity(state.entityId);
      else $("#sheet").innerHTML = `<p class="muted">Choisis une fiche.</p>`;
    }
  } catch (e) {
    toast(e.message);
    if (el.dataset.sheet === "portrait") await showEntity(state.entityId);
  }
}

async function onSheetSubmit(ev) {
  ev.preventDefault();
  const form = ev.target;
  const { kind, data, note } = readSheetForm(form);
  try {
    if (form.dataset.new === "1") {
      const { id } = await api(storyUrl("/entities"), { method: "POST", body: { kind, data, note } });
      state.entityId = id;
    } else {
      await api(storyUrl(`/entities/${state.entityId}`), { method: "PUT", body: { data, note } });
    }
    state.editingSheet = false;
    await renderBible();
  } catch (e) {
    toast(e.message);
  }
}

// --------------------------------------------------------------- chronologie
async function renderTimeline() {
  const select = $("#tl-entity");
  const current = select.value;
  state.bibleItems = await api(storyUrl("/bible"));
  select.innerHTML = `<option value="">Toute l'histoire</option>` + state.bibleItems
    .filter((e) => e.kind !== "lore")
    .map((e) => `<option value="${e.id}" ${String(e.id) === current ? "selected" : ""}>${esc(e.nom)} (${state.meta.kinds[e.kind]})</option>`).join("");
  const params = new URLSearchParams({ min_importance: $("#tl-importance").value });
  if (select.value) params.set("entity_id", select.value);
  const events = await api(storyUrl(`/timeline?${params}`));
  $("#timeline").innerHTML = events.length ? events.map((e) => `<li class="imp-${e.importance}">
      <div class="when">Tour ${e.depth}${e.world_date ? " · " + esc(e.world_date) : ""} · <span class="stars">${stars(e.importance)}</span></div>
      <h4>${esc(e.title)}</h4>
      <div>${esc(e.description)}</div>
      <div class="chips">${[...e.entities, e.location, e.arc].filter(Boolean).map((n) => `<span class="chip">${esc(n)}</span>`).join("")}
        <button class="ghost small" data-del-event="${e.id}" title="Supprimer cet événement de la mémoire">×</button></div>
    </li>`).join("") : `<p class="muted">Aucun événement pour ce filtre.</p>`;
}

// ------------------------------------------------------------- propositions
async function renderProposals() {
  const list = await api(storyUrl("/proposals"));
  setBadge(list.length);
  $("#accept-all").hidden = !list.length;
  $("#proposals").innerHTML = list.length ? list.map((p) => `<div class="proposal" data-id="${p.id}">
      <h4>${esc(p.entity_name)} <span class="muted">· tour ${p.depth}</span></h4>
      <ul>${p.descriptions.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>
      ${p.note ? `<div>${esc(p.note)}</div>` : ""}
      ${p.evidence ? `<blockquote>${esc(p.evidence)}</blockquote>` : ""}
      <div class="actions"><button class="ghost small" data-resolve="0">Refuser</button><button class="small" data-resolve="1">Accepter</button></div>
    </div>`).join("") : `<p class="muted">Aucune évolution en attente.</p>`;
}

async function resolveProposal(id, accept) {
  await api(storyUrl(`/proposals/${id}`), { method: "POST", body: { accept } });
}

// ---------------------------------------------------------- galerie, branches
async function renderGallery() {
  const images = await api(storyUrl("/images"));
  $("#gallery").innerHTML = images.length ? images.slice().reverse().map((img) => `<figure>
      <img src="/files/${state.slug}/images/${img.filename}" alt="${esc(img.caption)}" data-zoom>
      <figcaption>${esc(img.caption)} <span class="muted">· ${img.kind} · tour ${state.story.turns.find((t) => t.id === img.turn_id)?.depth ?? "?"}</span>
        <details><summary>prompt · seed ${img.seed}</summary>${esc(img.prompt)}</details></figcaption>
    </figure>`).join("") : `<p class="muted">Pas encore d'image. Bouton 🎨 sur un tour ou une fiche.</p>`;
}

async function renderBranches() {
  const tree = await api(storyUrl("/tree"));
  const byId = new Map(tree.turns.map((t) => [t.id, t]));
  const onPath = new Set(tree.path);
  const leaves = tree.turns.filter((t) => t.n_children === 0).sort((a, b) => b.id - a.id);
  const headTurn = byId.get(tree.head);
  const note = headTurn && headTurn.n_children
    ? `<p class="suggest">Tu es revenu au tour ${headTurn.depth} : les suites déjà écrites restent ci-dessous.</p>` : "";
  $("#branches").innerHTML = note + leaves.map((leaf) => {
    let node = leaf;
    while (node && !onPath.has(node.id)) node = byId.get(node.parent_id);
    const current = onPath.has(leaf.id);
    const diverge = current ? "branche courante" : node ? `diverge après le tour ${node.depth}` : "autre ouverture";
    return `<div class="branch ${current ? "current" : ""}">
      <div><strong>Tour ${leaf.depth}</strong><div class="muted">${diverge}<br>${new Date(leaf.created_at).toLocaleString("fr-FR")}</div></div>
      <div class="excerpt">…${esc(leaf.narrator_tail)}</div>
      ${leaf.id === tree.head ? "" : `<button class="ghost small" data-goto="${leaf.id}">Aller</button>`}
    </div>`;
  }).join("");
}

async function renderMemory() {
  const mem = await api(storyUrl("/memory"));
  const block = (title, items) => items.length
    ? `<h3>${title}</h3>` + items.slice().reverse().map((s) => `<div class="summary-block"><div class="when">tours ${s.start_depth}–${s.end_depth}</div>${paragraphs(s.content)}</div>`).join("")
    : "";
  const last = state.story.turns.at(-1);
  $("#memory").innerHTML = `<p class="muted">Ce que le narrateur retient au-delà des derniers tours : chronique roulante, chapitres, scènes. Valable pour la branche courante.</p>
    ${last ? `<h3>Contexte injecté au dernier tour</h3><div class="ctx">${esc(contextText(last))}</div>` : ""}
    ${block("Chronique", mem.chronique.slice(-1))}${block("Chapitres", mem.chapitres)}${block("Scènes", mem.scenes)}
    ${!mem.scenes.length ? `<p class="muted">Aucun résumé pour l'instant : ils apparaissent après quelques tours.</p>` : ""}`;
}

// ------------------------------------------------------------------ réglages
async function renderSettings() {
  const settings = state.story.settings;
  const health = await api("/api/health");
  $("#settings").innerHTML = Object.keys(state.meta.default_settings).map((key) => LONG_FIELDS.has(key)
    ? `<label>${SETTING_LABELS[key]}<textarea name="${key}" rows="${key === "style_guide" ? 8 : 3}">${esc(settings[key])}</textarea></label>`
    : `<label>${SETTING_LABELS[key]}<input name="${key}" value="${esc(settings[key])}"></label>`).join("") + `
    <div class="actions">
      <button type="button" class="ghost" id="backup-btn">Sauvegarder maintenant (SQLite + export + git)</button>
      <button type="submit">Enregistrer les réglages</button>
    </div>
    <p class="muted">Modèles (config.toml) : narrateur <code>${esc(health.models.narrateur)}</code> · mémoire <code>${esc(health.models.memoire)}</code> ·
      embeddings <code>${esc(health.models.embeddings)}</code> · image <code>${esc(health.models.image)}</code></p>
    <fieldset class="danger-zone">
      <legend>Supprimer cette histoire</legend>
      <p class="muted">Elle disparaît de l'application avec sa bible et ses images. Le dossier est déplacé dans
        <code>stories/_corbeille</code> sur le PC : récupérable en le remettant dans <code>stories/</code>.</p>
      <label>Pour confirmer, tape le titre : <strong>${esc(settings.title)}</strong>
        <input id="delete-confirm" autocomplete="off" autocapitalize="off"></label>
      <div class="actions"><button type="button" class="danger" id="delete-story" disabled>Supprimer l'histoire</button></div>
    </fieldset>`;
}

async function deleteCurrentStory() {
  const title = state.story.settings.title;
  const result = await api(storyUrl(""), { method: "DELETE" });
  toast(`« ${title} » supprimée (${result.trash}).`, false);
  state.slug = null;
  state.story = null;
  try { localStorage.removeItem("narrationbot.slug"); } catch { /* stockage indisponible */ }
  $("#turns").innerHTML = "";
  $("#recap").hidden = true;
  await loadStories();
}

// --------------------------------------------------------------------- santé
async function refreshHealth() {
  try {
    const h = await api("/api/health");
    $("#pill-ollama").className = `pill ${h.ollama.ok ? "ok" : "ko"}`;
    $("#pill-ollama").title = h.ollama.ok ? `Ollama ${h.ollama.version}` : h.ollama.error;
    const comfyState = h.comfyui.ok ? "ok" : h.comfyui.autostart ? "idle" : "ko";
    $("#pill-comfy").className = `pill ${comfyState}`;
    $("#pill-comfy").title = { ok: h.comfyui.device, idle: "En veille : démarre à la première illustration (~1 min)",
      ko: "ComfyUI éteint : scripts/start_comfyui.ps1" }[comfyState];
  } catch { /* serveur en redémarrage */ }
}

async function pollStatus() {
  if (!state.slug) return;
  try {
    const s = await api(storyUrl("/status"));
    const jobs = Object.entries(s.jobs);
    $("#jobs").hidden = !jobs.length;
    $("#jobs").textContent = jobs.map(([k, v]) => `${k} : ${v}`).join(" · ");
    setBadge(s.pending_proposals);
    if (state.jobsWereRunning && !jobs.length && !state.streaming && !state.editingSheet) {
      state.story = await api(storyUrl());
      if (["recit", "proposals", "timeline", "memory"].includes(state.view)) showView(state.view);
      if (state.view === "bible") renderBible();
    }
    state.jobsWereRunning = jobs.length > 0;
  } catch { /* ignoré */ }
}

// ------------------------------------------------------------------ amorçage
async function init() {
  state.meta = await api("/api/meta");
  $("#new-kind").innerHTML = Object.entries(state.meta.kinds).map(([k, l]) => `<option value="${k}">${l}</option>`).join("");

  $("#tabs").addEventListener("click", (ev) => { const b = ev.target.closest("button[data-view]"); if (b) showView(b.dataset.view); });
  $("#story-select").addEventListener("change", (ev) => ev.target.value && selectStory(ev.target.value));
  $("#turns").addEventListener("click", onTurnsClick);
  $("#composer").addEventListener("submit", onCompose);
  $("#input").addEventListener("keydown", (ev) => { if (ev.key === "Enter" && ev.ctrlKey) $("#composer").requestSubmit(); });
  $("#stop").addEventListener("click", () => state.streaming?.abort());
  $("#recap-btn").addEventListener("click", () => sessionStart(true));
  $("#bible-filter").addEventListener("input", drawBibleList);
  $("#bible-items").addEventListener("click", (ev) => { const b = ev.target.closest(".entity-item"); if (b) showEntity(Number(b.dataset.id)).catch((e) => toast(e.message)); });
  $("#new-entity-btn").addEventListener("click", () => {
    state.editingSheet = true;
    $("#sheet").innerHTML = sheetForm($("#new-kind").value, {}, true);
  });
  $("#sheet").addEventListener("click", onSheetClick);
  $("#sheet").addEventListener("submit", onSheetSubmit);
  $("#tl-entity").addEventListener("change", () => renderTimeline());
  $("#tl-importance").addEventListener("change", () => renderTimeline());
  $("#timeline").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-del-event]");
    if (b && confirm("Retirer cet événement de la mémoire ?")) {
      await api(storyUrl(`/events/${b.dataset.delEvent}`), { method: "DELETE" });
      renderTimeline();
    }
  });
  $("#proposals").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-resolve]");
    if (!b) return;
    try {
      await resolveProposal(Number(b.closest(".proposal").dataset.id), b.dataset.resolve === "1");
      await renderProposals();
    } catch (e) { toast(e.message); }
  });
  $("#accept-all").addEventListener("click", async () => {
    const ids = [...document.querySelectorAll("#proposals .proposal")].map((p) => Number(p.dataset.id));
    for (const id of ids) await resolveProposal(id, true);
    await renderProposals();
  });
  $("#gallery").addEventListener("click", (ev) => {
    const img = ev.target.closest("[data-zoom]");
    if (img) { $("#lightbox-img").src = img.src; $("#lightbox").showModal(); }
  });
  $("#branches").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-goto]");
    if (!b) return;
    await api(storyUrl("/head"), { method: "POST", body: { turn_id: Number(b.dataset.goto) } });
    await refreshStory();
    showView("recit");
  });
  $("#settings").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = Object.fromEntries(new FormData(ev.target).entries());
    try {
      await api(storyUrl("/settings"), { method: "PUT", body });
      await refreshStory();
      await loadStories(state.slug);
      toast("Réglages enregistrés.", false);
    } catch (e) { toast(e.message); }
  });
  $("#settings").addEventListener("input", (ev) => {
    if (ev.target.id === "delete-confirm") $("#delete-story").disabled = ev.target.value.trim() !== state.story.settings.title;
  });
  $("#settings").addEventListener("click", async (ev) => {
    if (ev.target.id === "delete-story") {
      ev.target.disabled = true;
      try { await deleteCurrentStory(); } catch (e) { toast(e.message); ev.target.disabled = false; }
      return;
    }
    if (ev.target.id !== "backup-btn") return;
    ev.target.disabled = true;
    try {
      const r = await api(storyUrl("/backup"), { method: "POST" });
      toast(`Sauvegarde : ${r.sqlite} · git : ${r.git}`, false);
    } catch (e) { toast(e.message); } finally { ev.target.disabled = false; }
  });

  $("#new-story-btn").addEventListener("click", () => $("#new-story").showModal());
  const form = $("#new-story-form");
  form.elements.genre.value = state.meta.default_settings.genre;
  form.elements.style_guide.value = state.meta.default_settings.style_guide;
  $("#new-story").addEventListener("close", async () => {
    if ($("#new-story").returnValue !== "create") return;
    const data = Object.fromEntries(new FormData(form).entries());
    try {
      const { slug } = await api("/api/stories", { method: "POST", body: data });
      await loadStories(slug);
      await streamTurn(storyUrl("/turns"), { text: data.opening || "Ouvre l'histoire à partir de la prémisse.", mode: "prologue" });
      form.reset();
      form.elements.genre.value = state.meta.default_settings.genre;
      form.elements.style_guide.value = state.meta.default_settings.style_guide;
    } catch (e) { toast(e.message); }
  });

  await refreshHealth();
  await loadStories();
  setInterval(pollStatus, 3000);
  setInterval(refreshHealth, 20000);
}

init().catch((e) => toast(e.message));

if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/sw.js").catch(() => { /* installation PWA indisponible : l'app fonctionne quand même */ });
}
