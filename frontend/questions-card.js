/**
 * A dashboard card that lists the questions Home Assistant has put on a phone, so each can be
 * answered here, its answer changed or removed, and the earlier ones looked over.
 *
 * The questions are read from the history of one sensor whose every state is one event: its state
 * is the moment of the event and its attributes say what happened, either a question being asked
 * or something becoming of one. An answer given here is handed to a script, which records it.
 */

const DAY_MS = 86400000;
// An answer and its removal are the household's word on a question. The other outcomes only say
// what happened to the notification, so they never undo an answer given earlier.
const DECIDES = new Set(["answered", "retracted"]);

const shown = (value) => (typeof value === "string" ? value : JSON.stringify(value));

/** The events among the sensor's states, whether they come from the history or from the live state. */
export function eventsFrom(states) {
  const found = [];
  for (const row of states) {
    if (!row) continue;
    const state = row.s ?? row.state;
    const said = row.a ?? row.attributes ?? {};
    const at = Date.parse(state);
    if (Number.isNaN(at) || !said.ask_id || !said.event) continue;
    found.push({ ...said, key: `${said.ask_id}|${said.event}|${state}`, at });
  }
  return found;
}

/** Every question among the events, newest first, with its present answer and what became of it. */
export function questions(events, now) {
  const asked = new Map();
  const fates = new Map();
  const once = [...new Map(events.map((event) => [event.key, event])).values()].sort((a, b) => a.at - b.at);
  for (const event of once) {
    if (event.event === "asked") {
      asked.set(event.ask_id, event);
    } else if (event.outcome !== "not_asked") {
      if (!fates.has(event.ask_id)) fates.set(event.ask_id, []);
      fates.get(event.ask_id).push(event);
    }
  }
  const found = [];
  for (const question of asked.values()) {
    const became = fates.get(question.ask_id) ?? [];
    const decided = became.findLast((fate) => DECIDES.has(fate.outcome));
    const last = became.at(-1);
    const minutes = Number(question.minutes) || 5;
    let status;
    if (decided) status = decided.outcome === "answered" ? "answered" : "removed";
    else if (last) status = last.outcome === "dismissed" ? "dismissed" : "left";
    else status = now < question.at + minutes * 60000 ? "on_phone" : "left";
    const answered = status === "answered";
    found.push({
      id: question.ask_id,
      askedAt: question.at,
      question: question.question ?? null,
      experiment: question.experiment ?? null,
      title: question.title ? shown(question.title) : null,
      message: shown(question.message ?? ""),
      choices: Array.isArray(question.choices) ? question.choices.map(shown) : [],
      status,
      answer: answered ? shown(decided.answer) : null,
      answeredAt: answered ? decided.at : null,
      answeredOn: answered ? (decided.source ?? null) : null,
      fates: became.length,
    });
  }
  return found.sort((a, b) => b.askedAt - a.askedAt);
}

/** The time of day, in the language and the 12 or 24 hour clock the person has chosen. */
export function clock(at, locale = {}) {
  const hour12 = locale.time_format === "12" ? true : locale.time_format === "24" ? false : undefined;
  return new Intl.DateTimeFormat(locale.language || undefined, { hour: hour12 === false ? "2-digit" : "numeric", minute: "2-digit", hour12 }).format(at);
}

export function day(at, locale = {}) {
  return new Intl.DateTimeFormat(locale.language || undefined, { weekday: "short", day: "numeric", month: "short" }).format(at);
}

/** How many midnights lie between two moments. */
export function daysApart(earlier, later) {
  const midnight = (moment) => new Date(moment).setHours(0, 0, 0, 0);
  return Math.round((midnight(later) - midnight(earlier)) / DAY_MS);
}

/** A moment as someone would say it today: "Today 08:34", "Yesterday 21:32", "Fri 11 Dec, 21:32". */
export function when(at, now, locale = {}) {
  const days = daysApart(at, now);
  if (days === 0) return `Today ${clock(at, locale)}`;
  if (days === 1) return `Yesterday ${clock(at, locale)}`;
  return `${day(at, locale)}, ${clock(at, locale)}`;
}

if (typeof customElements !== "undefined") {
  const TAG = "scene-automation-questions";
  // The recorder writes states to the history in batches a few seconds apart.
  const WRITTEN_AFTER_MS = 6000;
  const CONFIRMED_WITHIN_MS = 8000;
  const SAYS = { on_phone: "On your phone now", left: "Not answered", dismissed: "Swiped away", removed: "Answer removed" };

  const STYLE = `
    :host { display: block; }
    .wrap { max-width: 760px; margin: 0 auto; padding: 16px; color: var(--primary-text-color); font-size: 14px; line-height: 1.4; }
    h2 { margin: 0 0 4px; font-size: 20px; font-weight: 500; }
    h3 { margin: 20px 0 8px; font-size: 14px; font-weight: 500; color: var(--secondary-text-color); }
    ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
    .q { border: 1px solid var(--divider-color); border-radius: 12px; padding: 12px 14px; scroll-margin: 72px; }
    .q.target { border-color: var(--primary-color); box-shadow: 0 0 0 1px var(--primary-color); }
    .title { font-size: 12px; color: var(--secondary-text-color); margin-bottom: 2px; }
    .text { font-size: 16px; overflow-wrap: anywhere; }
    .meta { margin-top: 4px; font-size: 12px; color: var(--secondary-text-color); }
    .said { display: flex; gap: 10px; align-items: flex-start; justify-content: space-between; margin-top: 10px; }
    .said span { border-left: 3px solid var(--primary-color); padding: 2px 0 2px 10px; overflow-wrap: anywhere; white-space: pre-wrap; }
    .answer { margin-top: 10px; display: grid; gap: 8px; }
    .choices, .row { display: flex; flex-wrap: wrap; gap: 8px; }
    .typed { display: flex; gap: 8px; align-items: flex-end; }
    textarea { flex: 1; min-width: 0; font: inherit; min-height: 40px; max-height: 40vh; box-sizing: border-box; padding: 9px 10px; resize: none; border: 1px solid var(--divider-color); border-radius: 8px; background: transparent; color: var(--primary-text-color); }
    textarea::placeholder { color: var(--secondary-text-color); }
    button { font: inherit; min-height: 40px; padding: 0 14px; border-radius: 20px; border: 1px solid var(--divider-color); background: transparent; color: var(--primary-text-color); cursor: pointer; }
    button.primary, button[aria-pressed="true"] { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
    button.quiet { flex: none; min-height: 32px; padding: 0 12px; color: var(--secondary-text-color); }
    button:disabled { opacity: 0.45; cursor: default; }
    button:focus-visible, textarea:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
    .note { font-size: 12px; color: var(--secondary-text-color); }
    .note:empty { display: none; }
    .note.bad, .status.bad { color: var(--error-color, #b3261e); }
    .none, .status, .foot { color: var(--secondary-text-color); }
    .status:empty { display: none; }
    .more { margin-top: 10px; }
    .foot { margin-top: 24px; display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; font-size: 12px; }
  `;

  const escaped = (text) => String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  class QuestionsCard extends HTMLElement {
    setConfig(config) {
      if (!config.entity) throw new Error("Name the sensor that logs the questions, as `entity`.");
      if (!String(config.script ?? "").startsWith("script.")) throw new Error("Name the script that records an answer, as `script`.");
      this._config = { title: "Questions", days: 14, ...config };
      this._days = Number(this._config.days) || 14;
      this._events = new Map();
      this._more = { open: 8, done: 8 };
      this._open = new Set();
      this._saving = new Map();
      this._drafts = new Map();
      this._refused = new Map();
      this._loaded = false;
      this._failed = null;
      this._all = false;
      this._tries = 0;
      if (!this.shadowRoot) {
        this.attachShadow({ mode: "open" });
        this.shadowRoot.addEventListener("click", (event) => this._clicked(event));
        this.shadowRoot.addEventListener("input", (event) => this._typed(event));
        this.shadowRoot.addEventListener("keydown", (event) => this._keyed(event));
      }
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <ha-card>
          <div class="wrap">
            <h2>${escaped(this._config.title)}</h2>
            <div class="status" aria-live="polite"></div>
            <section data-part="open"></section>
            <section data-part="done"></section>
            <div class="foot"></div>
          </div>
        </ha-card>`;
      this._paint();
      if (this._hass) this._load();
    }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (!this._config) return;
      if (first) {
        this._load();
        return;
      }
      const live = hass.states[this._config.entity];
      if (live === this._live) return;
      this._live = live;
      if (this._take([live])) {
        this._paint();
        this._settle();
      }
    }

    connectedCallback() {
      this._moved = () => {
        const asked = new URLSearchParams(window.location.search).get("ask");
        if (asked && asked !== this._target) {
          this._target = asked;
          this._arrived = false;
          if (this._config) this._paint();
        }
      };
      this._back = () => {
        if (document.visibilityState === "visible" && this._hass && this._config) this._load();
      };
      window.addEventListener("location-changed", this._moved);
      window.addEventListener("popstate", this._moved);
      document.addEventListener("visibilitychange", this._back);
      this._moved();
    }

    disconnectedCallback() {
      window.removeEventListener("location-changed", this._moved);
      window.removeEventListener("popstate", this._moved);
      document.removeEventListener("visibilitychange", this._back);
      clearTimeout(this._settling);
      for (const saving of this._saving.values()) clearTimeout(saving.timer);
    }

    getCardSize() {
      return 12;
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6, min_rows: 6 };
    }

    static getStubConfig() {
      return { entity: "sensor.phone_question_log", script: "script.answer_phone_question" };
    }

    _take(states) {
      let added = false;
      for (const event of eventsFrom(states)) {
        if (!this._events.has(event.key)) added = true;
        this._events.set(event.key, event);
      }
      return added;
    }

    async _load() {
      clearTimeout(this._settling);
      const entity = this._config.entity;
      try {
        const found = await this._hass.callWS({
          type: "history/history_during_period",
          start_time: new Date(Date.now() - this._days * DAY_MS).toISOString(),
          entity_ids: [entity],
          minimal_response: false,
          no_attributes: false,
          significant_changes_only: false,
        });
        const rows = found?.[entity] ?? [];
        this._take(rows);
        this._live = this._hass.states[entity];
        const [live] = eventsFrom([this._live]);
        this._take([this._live]);
        this._loaded = true;
        this._failed = null;
        // The newest event may not be in the history yet; until it is, an event fired just before it may be missing too.
        const written = !live || eventsFrom(rows).some((event) => event.key === live.key);
        if (written) this._tries = 0;
        else if (this._tries < 5) this._settle();
      } catch (error) {
        this._failed = error?.message ?? String(error);
      }
      this._paint();
    }

    // Two events fired together can reach this page as one update that shows only the second, so the
    // history is read again once the recorder has had time to write both.
    _settle() {
      clearTimeout(this._settling);
      this._tries += 1;
      this._settling = setTimeout(() => this._load(), WRITTEN_AFTER_MS);
    }

    _questions() {
      return questions([...this._events.values()], Date.now());
    }

    _paint() {
      const root = this.shadowRoot;
      const held = this._held();
      const all = this._questions();
      for (const question of all) {
        const saving = this._saving.get(question.id);
        if (saving && question.fates > saving.fates) this._saved(question.id);
        // Someone who came here for a question that takes a typed answer finds its box ready.
        if (question.id === this._target && !this._arrived && question.status !== "answered" && !question.choices.length) this._open.add(question.id);
      }
      const parts = { open: all.filter((question) => question.status !== "answered"), done: all.filter((question) => question.status === "answered") };
      const names = { open: "To answer", done: "Answered" };
      const empty = { open: "Nothing is waiting for an answer.", done: "Nothing has been answered yet." };
      for (const [part, list] of Object.entries(parts)) {
        const target = list.findIndex((question) => question.id === this._target);
        if (target >= this._more[part]) this._more[part] = target + 1;
        const visible = list.slice(0, this._more[part]);
        const rest = list.length - visible.length;
        root.querySelector(`[data-part="${part}"]`).innerHTML = `
          <h3>${names[part]}${list.length ? ` (${list.length})` : ""}</h3>
          ${visible.length ? `<ul>${visible.map((question) => this._item(question)).join("")}</ul>` : this._loaded ? `<p class="none">${empty[part]}</p>` : ""}
          ${rest > 0 ? `<button class="more" data-do="more" data-part="${part}">Show ${Math.min(rest, 20)} more</button>` : ""}`;
      }
      const status = root.querySelector(".status");
      status.classList.toggle("bad", Boolean(this._failed));
      status.innerHTML = this._failed
        ? `The questions could not be read: ${escaped(this._failed)} <button data-do="reload">Try again</button>`
        : this._loaded ? "" : "Reading the questions…";
      root.querySelector(".foot").innerHTML = !this._loaded ? "" : this._all
        ? "These are all the questions there are."
        : `<span>Showing questions asked since ${escaped(day(Date.now() - this._days * DAY_MS, this._hass?.locale))}.</span><button class="quiet" data-do="further">Look further back</button>`;
      for (const box of root.querySelectorAll("textarea")) this._fit(box);
      this._hold(held);
      if (this._target && !this._arrived) {
        const there = root.querySelector(".q.target");
        if (there) {
          this._arrived = true;
          there.scrollIntoView({ block: "center" });
        }
      }
    }

    _item(question) {
      const answered = question.status === "answered";
      const open = this._open.has(question.id);
      const saving = this._saving.has(question.id);
      const off = saving ? "disabled" : "";
      const locale = this._hass?.locale;
      const asked = when(question.askedAt, Date.now(), locale);
      let became = SAYS[question.status];
      if (answered) {
        const sameDay = daysApart(question.askedAt, question.answeredAt) === 0;
        const moment = sameDay ? clock(question.answeredAt, locale) : when(question.answeredAt, Date.now(), locale);
        became = `Answered ${moment}${question.answeredOn === "phone" ? " on the phone" : question.answeredOn === "page" ? " here" : ""}`;
      }
      const offered = question.choices.length > 0;
      const choices = offered && (!answered || open)
        ? `<div class="choices">${question.choices.map((choice) => `<button data-do="choose" data-answer="${escaped(choice)}" aria-pressed="${answered && choice === question.answer}" ${off}>${escaped(choice)}</button>`).join("")}${open ? "" : `<button class="quiet" data-do="open" ${off}>Something else</button>`}</div>`
        : "";
      const other = answered && !question.choices.includes(question.answer) ? question.answer : "";
      const label = offered ? "Something else" : "Your answer";
      const typed = open
        ? `<div class="typed">
             <textarea rows="1" aria-label="${label}" placeholder="${label}" ${off}>${escaped(this._drafts.get(question.id) ?? other)}</textarea>
             <button class="primary" data-do="save" ${off}>Save</button>
           </div>
           <div class="row">${answered ? `<button data-do="remove" ${off}>Remove answer</button>` : ""}<button data-do="cancel" ${off}>Cancel</button></div>`
        : "";
      const start = !answered && !open && !offered ? `<div class="row"><button data-do="open" ${off}>Answer</button></div>` : "";
      const refused = this._refused.get(question.id);
      return `
        <li class="q${question.id === this._target ? " target" : ""}" data-id="${escaped(question.id)}">
          ${question.title ? `<div class="title">${escaped(question.title)}</div>` : ""}
          <div class="text">${escaped(question.message)}</div>
          <div class="meta">${escaped(asked)} · ${escaped(became)}</div>
          ${answered ? `<div class="said"><span>${escaped(question.answer)}</span>${open ? "" : `<button class="quiet" data-do="open" ${off}>Change</button>`}</div>` : ""}
          ${choices || typed || start ? `<div class="answer">${choices}${typed}${start}</div>` : ""}
          <div class="note${refused ? " bad" : ""}" aria-live="polite">${saving ? "Saving…" : escaped(refused ?? "")}</div>
        </li>`;
    }

    _fit(box) {
      box.style.height = "auto";
      box.style.height = `${box.scrollHeight + 2}px`;
    }

    /** Where the cursor is, so that redrawing the list does not take it out of the box being typed in. */
    _held() {
      const box = this.shadowRoot.activeElement;
      if (!box || box.tagName !== "TEXTAREA") return null;
      return { id: box.closest(".q").dataset.id, start: box.selectionStart, end: box.selectionEnd };
    }

    _box(id) {
      return [...this.shadowRoot.querySelectorAll(".q")].find((item) => item.dataset.id === id)?.querySelector("textarea");
    }

    _hold(held) {
      if (!held) return;
      const box = this._box(held.id);
      if (!box || box.disabled) return;
      box.focus({ preventScroll: true });
      box.setSelectionRange(held.start, held.end);
    }

    _typed(event) {
      if (event.target.tagName !== "TEXTAREA") return;
      this._drafts.set(event.target.closest(".q").dataset.id, event.target.value);
      this._fit(event.target);
    }

    _keyed(event) {
      if (event.target.tagName !== "TEXTAREA" || event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      this._typedAnswer(event.target.closest(".q"));
    }

    _typedAnswer(item) {
      const id = item.dataset.id;
      const said = item.querySelector("textarea").value.trim();
      if (said) {
        this._answer(id, said);
      } else {
        this._refused.set(id, "Type an answer first.");
        this._paint();
      }
    }

    _clicked(event) {
      const button = event.target.closest("button[data-do]");
      if (!button) return;
      const id = button.closest(".q")?.dataset.id;
      const act = button.dataset.do;
      if (act === "choose") this._answer(id, button.dataset.answer);
      else if (act === "save") this._typedAnswer(button.closest(".q"));
      else if (act === "remove") this._answer(id, null);
      else if (act === "open" || act === "cancel") {
        if (act === "open") this._open.add(id);
        else this._open.delete(id);
        this._drafts.delete(id);
        this._refused.delete(id);
        this._paint();
        if (act === "open") this._box(id)?.focus();
      } else if (act === "more") {
        this._more[button.dataset.part] += 20;
        this._paint();
      } else if (act === "further") this._further();
      else if (act === "reload") this._load();
    }

    async _further() {
      const before = this._events.size;
      this._days += 30;
      await this._load();
      if (!this._failed && this._events.size === before) this._all = true;
      this._paint();
    }

    async _answer(id, answer) {
      const question = this._questions().find((candidate) => candidate.id === id);
      if (!question || this._saving.has(id)) return;
      this._refused.delete(id);
      this._saving.set(id, { fates: question.fates, timer: null });
      this._paint();
      try {
        await this._hass.callService("script", this._config.script.slice("script.".length), {
          ask_id: id,
          ...(question.question ? { question: question.question } : {}),
          ...(question.experiment ? { experiment: question.experiment } : {}),
          ...(answer === null ? {} : { answer }),
        });
      } catch (error) {
        this._saving.delete(id);
        this._refused.set(id, `That was not saved: ${error?.message ?? error}`);
        this._paint();
        return;
      }
      const saving = this._saving.get(id);
      if (!saving) return;
      // The answer shows here once the log has it. If it does not turn up, say so instead of pretending.
      saving.timer = setTimeout(async () => {
        await this._load();
        if (!this._saving.has(id)) return;
        this._saving.delete(id);
        this._refused.set(id, "That answer has not reached the log. Try again.");
        this._paint();
      }, CONFIRMED_WITHIN_MS);
      this._paint();
    }

    _saved(id) {
      clearTimeout(this._saving.get(id)?.timer);
      this._saving.delete(id);
      this._open.delete(id);
      this._drafts.delete(id);
    }
  }

  customElements.define(TAG, QuestionsCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "Questions",
    description: "Answer the questions Home Assistant has put on a phone, and look over or change earlier answers.",
  });
}
