/**
 * A dashboard card for marking named zones in the view of a radar that reports where each person is.
 *
 * It draws the radar's view from above with every person the radar sees right now, so a zone can be
 * marked by standing in it: tap the zone's name, move about the way that spot is normally used, tap
 * Done. Zones are kept in the radar's own coordinates and unit.
 */

const UNITS = {
  in: { width: 300, depth: 240, ring: 48, digits: 0, per: 12, name: "ft" },
  ft: { width: 25, depth: 20, ring: 4, digits: 1, per: 1, name: "ft" },
  mm: { width: 7600, depth: 6000, ring: 1000, digits: 0, per: 1000, name: "m" },
  cm: { width: 760, depth: 600, ring: 100, digits: 0, per: 100, name: "m" },
  m: { width: 7.6, depth: 6, ring: 1, digits: 2, per: 1, name: "m" },
};

/** The convex outline of a set of points, counter-clockwise. */
export function hull(points) {
  const sorted = [...new Map(points.map((p) => [p.join(","), p])).values()].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (sorted.length < 3) return sorted;
  const turn = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (ordered) => {
    const kept = [];
    for (const point of ordered) {
      while (kept.length >= 2 && turn(kept[kept.length - 2], kept[kept.length - 1], point) <= 0) kept.pop();
      kept.push(point);
    }
    return kept.slice(0, -1);
  };
  return [...half(sorted), ...half([...sorted].reverse())];
}

export function area(polygon) {
  let twice = 0;
  polygon.forEach(([x, y], i) => {
    const [nx, ny] = polygon[(i + 1) % polygon.length];
    twice += x * ny - nx * y;
  });
  return Math.abs(twice) / 2;
}

export function centre(points) {
  return [0, 1].map((axis) => points.reduce((sum, p) => sum + p[axis], 0) / points.length);
}

export function inside([x, y], polygon) {
  let within = false;
  polygon.forEach(([ax, ay], i) => {
    const [bx, by] = polygon[(i + polygon.length - 1) % polygon.length];
    if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) within = !within;
  });
  return within;
}

/** A radar now and then places someone far from where they are; those readings would stretch a zone. */
function withoutStrays(readings) {
  if (readings.length < 20) return readings;
  const middle = (axis) => readings.map((p) => p[axis]).sort((a, b) => a - b)[readings.length >> 1];
  const [mx, my] = [middle(0), middle(1)];
  const far = readings.map(([x, y]) => Math.hypot(x - mx, y - my));
  const limit = [...far].sort((a, b) => a - b)[Math.floor(0.95 * (far.length - 1))];
  return readings.filter((_, i) => far[i] <= limit);
}

function fewer(polygon, most) {
  const kept = [...polygon];
  while (kept.length > most) {
    const cost = kept.map((_, i) => area([kept[(i + kept.length - 1) % kept.length], kept[i], kept[(i + 1) % kept.length]]));
    kept.splice(cost.indexOf(Math.min(...cost)), 1);
  }
  return kept;
}

/**
 * The zone that readings taken while standing in it describe: their outline, pushed out by `pad`
 * because the readings mark the middle of a body, not its edges.
 */
export function outline(readings, pad, most = 8) {
  const kept = withoutStrays(readings);
  const around = hull(kept);
  const [cx, cy] = centre(kept);
  if (around.length < 3 || area(around) < pad * pad) {
    const reach = Math.max(...kept.map(([x, y]) => Math.hypot(x - cx, y - cy))) + 2 * pad;
    return Array.from({ length: 8 }, (_, i) => {
      const angle = (i + 0.5) * (Math.PI / 4);
      return [cx + reach * Math.cos(angle), cy + reach * Math.sin(angle)];
    });
  }
  const pushed = around.map(([x, y]) => {
    const away = Math.hypot(x - cx, y - cy) || 1;
    return [x + ((x - cx) / away) * pad, y + ((y - cy) / away) * pad];
  });
  return fewer(pushed, most);
}

/** Where a radar position lands on a map `width` across and `depth` deep, turned and mirrored as asked. */
export function toMap([x, y], view, width, depth) {
  let u = x + width / 2;
  if (view.mirror) u = width - u;
  if (view.turn === 1) return [depth - y, u];
  if (view.turn === 2) return [width - u, depth - y];
  if (view.turn === 3) return [y, width - u];
  return [u, y];
}

export function fromMap([a, b], view, width, depth) {
  let [u, v] = [a, b];
  if (view.turn === 1) [u, v] = [b, depth - a];
  if (view.turn === 2) [u, v] = [width - a, depth - b];
  if (view.turn === 3) [u, v] = [width - b, a];
  if (view.mirror) u = width - u;
  return [u - width / 2, v];
}

export function mapSize(view, width, depth) {
  return view.turn % 2 ? [depth, width] : [width, depth];
}

if (typeof HTMLElement !== "undefined") {
  const SVG = "http://www.w3.org/2000/svg";
  const TAG = "scene-automation-zone-marker";
  const TAIL_MS = 2500;
  const TICK_MS = 300;
  const KEEP_AFTER_MS = 600;

  const STYLE = `
    :host { display: block; --person: #f47230; --zone: #00b894; }
    :host([dark]) { --person: #e76624; --zone: #00a888; }
    .wrap { max-width: 760px; margin: 0 auto; padding: 16px; color: var(--primary-text-color); font-size: 14px; line-height: 1.4; }
    h2 { margin: 0; font-size: 20px; font-weight: 500; }
    .where { color: var(--secondary-text-color); min-height: 20px; margin: 2px 0 10px; }
    svg { display: block; width: 100%; height: auto; max-height: 68vh; touch-action: none; user-select: none; -webkit-user-select: none; }
    .edge { fill: none; stroke: var(--divider-color); }
    .ring, .cone { fill: none; stroke: var(--divider-color); }
    .ringname { fill: var(--secondary-text-color); }
    .sensor { fill: var(--primary-text-color); }
    .trail { fill: none; stroke: var(--secondary-text-color); stroke-linecap: round; opacity: 0.35; }
    .zone { fill: var(--zone); fill-opacity: 0.14; stroke: var(--zone); cursor: move; }
    .zone.here { fill-opacity: 0.42; }
    .zonename { fill: var(--primary-text-color); stroke: var(--card-background-color, #fff); paint-order: stroke; pointer-events: none; }
    .corner { fill: var(--card-background-color, #fff); stroke: var(--zone); pointer-events: none; }
    .grip { fill: transparent; cursor: grab; }
    .drawing, .taking { fill: none; stroke: var(--zone); }
    .reading { fill: var(--person); opacity: 0.45; }
    .tail { fill: none; stroke: var(--person); stroke-linecap: round; stroke-linejoin: round; opacity: 0.6; }
    .person { fill: var(--person); stroke: var(--card-background-color, #fff); }
    .key { display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: center; margin: 8px 0; color: var(--secondary-text-color); font-size: 12px; }
    .key span { display: inline-flex; align-items: center; gap: 5px; }
    .key i { display: inline-block; box-sizing: border-box; }
    .key .k-sensor { width: 8px; height: 8px; background: var(--primary-text-color); transform: rotate(45deg); }
    .key .k-person { width: 12px; height: 12px; border-radius: 50%; background: var(--person); }
    .key .k-trail { width: 12px; height: 12px; border-radius: 50%; background: var(--secondary-text-color); opacity: 0.35; }
    .key .k-zone { width: 16px; height: 12px; border: 2px solid var(--zone); background: color-mix(in srgb, var(--zone) 14%, transparent); }
    .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 10px 0; }
    .hint { color: var(--secondary-text-color); margin: 10px 0 0; }
    button { font: inherit; min-height: 40px; padding: 0 14px; border-radius: 20px; border: 1px solid var(--divider-color); background: transparent; color: var(--primary-text-color); cursor: pointer; }
    button.primary { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
    button:disabled { opacity: 0.45; cursor: default; }
    .marking { border: 1px solid var(--zone); border-radius: 12px; padding: 10px 12px; margin: 10px 0; }
    .marking p { margin: 0 0 8px; }
    table { width: 100%; border-collapse: collapse; margin-top: 8px; }
    th { text-align: left; font-weight: 500; color: var(--secondary-text-color); font-size: 12px; padding: 4px 6px; }
    td { padding: 4px 6px; border-top: 1px solid var(--divider-color); vertical-align: middle; }
    tr.picked td { background: color-mix(in srgb, var(--zone) 10%, transparent); }
    td.size { white-space: nowrap; color: var(--secondary-text-color); }
    td.now { white-space: nowrap; width: 1%; }
    tr.here td.now::before { content: "● here"; color: var(--primary-text-color); }
    td.last { width: 1%; }
    input { font: inherit; width: 100%; min-height: 36px; box-sizing: border-box; padding: 0 8px; border: 1px solid var(--divider-color); border-radius: 8px; background: transparent; color: var(--primary-text-color); }
    .none { color: var(--secondary-text-color); margin: 8px 0; }
    .status { color: var(--secondary-text-color); }
    .status.bad { color: var(--error-color, #b3261e); }
  `;

  const draw = (name, attributes = {}, text) => {
    const made = document.createElementNS(SVG, name);
    for (const [key, value] of Object.entries(attributes)) made.setAttribute(key, value);
    if (text !== undefined) made.textContent = text;
    return made;
  };
  const escaped = (text) => String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  class ZoneMarkerCard extends HTMLElement {
    setConfig(config) {
      if (!config.room) throw new Error("Name the room these zones belong to, as `room`.");
      if (!Array.isArray(config.targets) || !config.targets.length || config.targets.some((t) => !t.x || !t.y)) {
        throw new Error("List the radar's targets as `targets`, each with an `x` and a `y` entity.");
      }
      if (config.unit && !UNITS[config.unit]) throw new Error(`Unit must be one of ${Object.keys(UNITS).join(", ")}.`);
      this._config = { names: ["Sink", "Stove", "Table", "Fridge", "Counter"], title: config.room, ...config };
      this._zones = [];
      this._view = { turn: 0, mirror: false };
      this._picked = null;
      this._marking = null;
      this._people = [];
      this._tails = this._config.targets.map(() => []);
      this._seen = new Set();
      this._last = [];
      this._drag = null;
      this._before = null;
      this._unsaved = false;
      this._ready = false;
      this._unit = null;
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      this._build();
      if (this._hass) this._read(this._hass.states);
    }

    set hass(hass) {
      this._hass = hass;
      this._read(hass.states);
    }

    connectedCallback() {
      this._clock = setInterval(() => this._tick(), TICK_MS);
      this._sized = new ResizeObserver(() => this._paint());
      this._sized.observe(this);
    }

    disconnectedCallback() {
      clearInterval(this._clock);
      clearTimeout(this._keeping);
      this._sized?.disconnect();
    }

    getCardSize() {
      return 10;
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6, min_rows: 6 };
    }

    get _store() {
      return `scene_automation_zones_${this._config.room}`;
    }

    _build() {
      this.shadowRoot.innerHTML = `
        <style>${STYLE}</style>
        <ha-card>
          <div class="wrap">
            <h2>${escaped(this._config.title)}</h2>
            <div class="where" aria-live="polite"></div>
            <svg role="img" aria-label="The radar's view from above, with the people it sees now and the zones marked so far"></svg>
            <div class="key">
              <span><i class="k-sensor"></i>Sensor</span>
              <span><i class="k-person"></i>Person now</span>
              <span><i class="k-trail"></i>Seen since this page opened</span>
              <span><i class="k-zone"></i>Zone</span>
            </div>
            <p class="hint">Turn or flip the map until it matches the room as you see it.</p>
            <div class="row">
              <button data-do="turn">Turn the map</button>
              <button data-do="mirror">Flip left and right</button>
            </div>
            <div class="mark"></div>
            <div class="list"></div>
            <div class="row">
              <button class="primary" data-do="save">Save zones</button>
              <button data-do="undo">Undo</button>
              <span class="status" aria-live="polite"></span>
            </div>
          </div>
        </ha-card>`;
      const root = this.shadowRoot;
      this._svg = root.querySelector("svg");
      this._where = root.querySelector(".where");
      this._mark = root.querySelector(".mark");
      this._list = root.querySelector(".list");
      this._status = root.querySelector(".status");
      this._undo = root.querySelector('[data-do="undo"]');
      this._saving = root.querySelector('[data-do="save"]');
      root.querySelector(".wrap").addEventListener("click", (event) => this._clicked(event));
      this._list.addEventListener("input", (event) => this._renamed(event));
      this._svg.addEventListener("pointerdown", (event) => this._down(event));
      this._svg.addEventListener("pointermove", (event) => this._move(event));
      this._svg.addEventListener("pointerup", (event) => this._up(event));
      this._svg.addEventListener("pointercancel", (event) => this._up(event));
      this._paint();
      this._panel();
    }


    _read(states) {
      if (!this._config || !states) return;
      const watched = this._config.targets.flatMap((t) => [states[t.x], states[t.y], t.active ? states[t.active] : undefined]);
      if (this._last.length && watched.every((state, i) => state === this._last[i])) return;
      this._last = watched;
      if (!this._unit) {
        const unit = this._config.unit || states[this._config.targets[0].x]?.attributes?.unit_of_measurement;
        if (!UNITS[unit]) return;
        this._unit = unit;
        this._measure = UNITS[unit];
        this._width = this._config.width || this._measure.width;
        this._depth = this._config.depth || this._measure.depth;
        this._load();
        this._paint();
      }
      const now = Date.now();
      this._people = [];
      this._config.targets.forEach((target, i) => {
        const [x, y] = [Number(states[target.x]?.state), Number(states[target.y]?.state)];
        const present = target.active ? states[target.active]?.state === "on" : x !== 0 || y !== 0;
        if (!present || !Number.isFinite(x) || !Number.isFinite(y)) return;
        this._people.push([x, y]);
        this._tails[i].push({ at: now, point: [x, y] });
        const cell = this._width / 75;
        const key = `${Math.round(x / cell)},${Math.round(y / cell)}`;
        if (!this._seen.has(key)) {
          this._seen.add(key);
          this._trailChanged = true;
        }
      });
      const dark = typeof this._hass?.themes?.darkMode === "boolean" ? this._hass.themes.darkMode : matchMedia("(prefers-color-scheme: dark)").matches;
      this.toggleAttribute("dark", dark);
      this._live();
    }

    _tick() {
      if (!this._unit) return;
      if (this._marking) {
        this._marking.readings.push(...this._people);
        this._marking.ticks += 1;
        this._mark.querySelector(".count").textContent = this._progress();
      }
      const oldest = Date.now() - TAIL_MS;
      this._tails.forEach((tail) => {
        while (tail.length && tail[0].at < oldest) tail.shift();
      });
      this._live();
    }


    async _load() {
      try {
        const kept = (await this._hass.callWS({ type: "frontend/get_user_data", key: this._store }))?.value;
        if (kept?.unit === this._unit) {
          this._zones = kept.zones || [];
          this._view = { turn: 0, mirror: false, ...kept.view };
          this._unsaved = Boolean(kept.unsaved);
          if (this._unsaved) this._say("These zones have changes that are not saved yet.");
        }
      } catch (error) {
        this._say(`Could not read the zones kept so far: ${error.message || error.code || error}`, true);
      }
      this._ready = true;
      this._paint();
      this._panel();
    }

    _changed() {
      this._unsaved = true;
      this._say("Changes not saved yet.");
      this._keep();
    }

    _keep() {
      clearTimeout(this._keeping);
      this._keeping = setTimeout(async () => {
        try {
          await this._hass.callWS({
            type: "frontend/set_user_data",
            key: this._store,
            value: { unit: this._unit, zones: this._zones, view: this._view, unsaved: this._unsaved },
          });
        } catch (error) {
          this._say(`Could not keep these zones: ${error.message || error.code || error}`, true);
        }
      }, KEEP_AFTER_MS);
    }

    async _save() {
      this._saving.disabled = true;
      try {
        await this._hass.callApi("POST", "events/scene_automation_zones_saved", {
          room: this._config.room,
          unit: this._unit,
          zones: this._zones,
          view: this._view,
        });
        this._unsaved = false;
        this._keep();
        const count = this._zones.length;
        this._say(`Saved ${count} zone${count === 1 ? "" : "s"} at ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.`);
      } catch (error) {
        this._say(`Could not save: ${error.body?.message || error.message || error}`, true);
      }
      this._saving.disabled = false;
    }

    _remember() {
      this._before = JSON.stringify(this._zones);
      this._undo.disabled = false;
    }

    _say(text, bad = false) {
      this._status.textContent = text;
      this._status.classList.toggle("bad", bad);
    }


    _scale() {
      return this._svg.getScreenCTM()?.a || 1;
    }

    _at(point) {
      return toMap(point, this._view, this._width, this._depth);
    }

    _length(value) {
      return `${Number((value / this._measure.per).toFixed(1))} ${this._measure.name}`;
    }

    _round(point) {
      const digits = this._measure.digits;
      return point.map((value) => Number(value.toFixed(digits)));
    }

    _paint() {
      if (!this._svg || !this._unit) return;
      const svg = this._svg;
      const [across, down] = mapSize(this._view, this._width, this._depth);
      const margin = Math.max(across, down) * 0.04;
      svg.setAttribute("viewBox", `${-margin} ${-margin} ${across + 2 * margin} ${down + 2 * margin}`);
      const px = 1 / this._scale();
      svg.replaceChildren();

      const clip = draw("clipPath", { id: "field" });
      clip.append(draw("rect", { x: 0, y: 0, width: across, height: down }));
      svg.append(clip);
      const grid = draw("g", { "clip-path": "url(#field)" });
      const sensor = this._at([0, 0]);
      const far = Math.hypot(this._width, this._depth);
      for (let reach = this._measure.ring; reach < far; reach += this._measure.ring) {
        grid.append(draw("circle", { class: "ring", cx: sensor[0], cy: sensor[1], r: reach, "stroke-width": px }));
      }
      for (const side of [-1, 1]) {
        const edge = this._at([side * far * Math.sin(Math.PI / 3), far * Math.cos(Math.PI / 3)]);
        grid.append(draw("line", { class: "cone", x1: sensor[0], y1: sensor[1], x2: edge[0], y2: edge[1], "stroke-width": px, "stroke-dasharray": `${4 * px} ${4 * px}` }));
      }
      svg.append(grid, draw("rect", { class: "edge", x: 0, y: 0, width: across, height: down, "stroke-width": px }));
      for (let reach = this._measure.ring; reach < this._depth; reach += this._measure.ring) {
        const [x, y] = this._at([0, reach]);
        svg.append(draw("text", { class: "ringname", x, y: y + 4 * px, "font-size": 11 * px, "text-anchor": "middle" }, this._length(reach)));
      }
      svg.append(draw("rect", {
        class: "sensor", x: sensor[0] - 5 * px, y: sensor[1] - 5 * px, width: 10 * px, height: 10 * px,
        transform: `rotate(45 ${sensor[0]} ${sensor[1]})`,
      }));

      this._trail = draw("path", { class: "trail", "stroke-width": (this._width / 75) * 0.9 });
      this._trailChanged = true;
      svg.append(this._trail);

      this._shapes = this._zones.map((zone, i) => {
        const shape = draw("polygon", {
          class: "zone", "data-zone": i, "stroke-width": (i === this._picked ? 3 : 2) * px,
          points: zone.points.map((p) => this._at(p).join(",")).join(" "),
        });
        svg.append(shape);
        return shape;
      });
      this._zones.forEach((zone) => {
        const corners = zone.points.map((p) => this._at(p));
        const [top, bottom] = [Math.min(...corners.map((c) => c[1])), Math.max(...corners.map((c) => c[1]))];
        const above = top - 19 * px > -margin;
        svg.append(draw("text", {
          class: "zonename", x: centre(corners)[0], y: above ? top - 6 * px : bottom + 16 * px,
          "font-size": 13 * px, "stroke-width": 3 * px, "text-anchor": "middle",
        }, zone.name));
      });
      this._pending = draw("g");
      this._now = draw("g");
      svg.append(this._pending, this._now);
      if (this._picked !== null && this._zones[this._picked]) {
        const corners = this._zones[this._picked].points.map((point) => this._at(point));
        const shortest = Math.min(...corners.map(([x, y], i) => {
          const [nx, ny] = corners[(i + 1) % corners.length];
          return Math.hypot(nx - x, ny - y);
        }));
        // A finger-sized grip on every corner of a small zone would leave none of its middle to move it by.
        const grip = Math.min(Math.max(0.4 * shortest, 7 * px), 18 * px);
        corners.forEach(([cx, cy], corner) => {
          svg.append(
            draw("circle", { class: "corner", cx, cy, r: 5 * px, "stroke-width": 2 * px }),
            draw("circle", { class: "grip", cx, cy, r: grip, "data-corner": corner }),
          );
        });
      }
      this._live();
    }

    _live() {
      if (!this._now || !this._unit) return;
      const px = 1 / this._scale();
      if (this._trailChanged) {
        const cell = this._width / 75;
        this._trail.setAttribute("d", [...this._seen].map((key) => {
          const [a, b] = this._at(key.split(",").map((n) => n * cell));
          return `M${a.toFixed(2)} ${b.toFixed(2)}h0`;
        }).join(""));
        this._trailChanged = false;
      }

      const pending = [];
      if (this._marking) {
        for (const reading of this._marking.readings.slice(-400)) {
          const [cx, cy] = this._at(reading);
          pending.push(draw("circle", { class: "reading", cx, cy, r: 2.5 * px }));
        }
        if (this._marking.readings.length >= 3) {
          pending.push(draw("polygon", {
            class: "taking", "stroke-width": 2 * px, "stroke-dasharray": `${5 * px} ${4 * px}`,
            points: outline(this._marking.readings, this._width / 50).map((p) => this._at(p).join(",")).join(" "),
          }));
        }
      }
      if (this._drag?.kind === "draw") {
        const [[ax, ay], [bx, by]] = [this._drag.from, this._drag.to];
        pending.push(draw("rect", {
          class: "drawing", x: Math.min(ax, bx), y: Math.min(ay, by), width: Math.abs(bx - ax), height: Math.abs(by - ay),
          "stroke-width": 2 * px, "stroke-dasharray": `${5 * px} ${4 * px}`,
        }));
      }
      this._pending.replaceChildren(...pending);

      const marks = [];
      this._tails.forEach((tail) => {
        if (tail.length > 1) {
          marks.push(draw("polyline", { class: "tail", "stroke-width": 2 * px, points: tail.map((step) => this._at(step.point).join(",")).join(" ") }));
        }
      });
      for (const person of this._people) {
        const [cx, cy] = this._at(person);
        marks.push(draw("circle", { class: "person", cx, cy, r: 9 * px, "stroke-width": 2 * px }));
      }
      this._now.replaceChildren(...marks);

      const occupied = this._zones.map((zone) => this._people.some((person) => inside(person, zone.points)));
      this._shapes?.forEach((shape, i) => shape.classList.toggle("here", occupied[i]));
      this._list.querySelectorAll("tr[data-row]").forEach((row) => row.classList.toggle("here", occupied[row.dataset.row]));
      const count = this._people.length;
      const names = this._zones.filter((_, i) => occupied[i]).map((zone) => zone.name);
      this._where.textContent = !count
        ? "The sensor sees nobody."
        : `The sensor sees ${count === 1 ? "1 person" : `${count} people`}${names.length ? ` — in ${names.join(" and ")}` : this._zones.length ? " — outside every zone" : ""}.`;
    }

    _progress() {
      return `${Math.round((this._marking.ticks * TICK_MS) / 1000)} s · ${this._marking.readings.length} readings`;
    }

    _panel() {
      if (!this._mark) return;
      if (this._marking) {
        this._mark.innerHTML = `
          <div class="marking">
            <p><strong>Marking ${escaped(this._marking.name)}.</strong> Stand there and move about the way you normally would, with nobody else in view. <span class="count">${this._progress()}</span></p>
            <div class="row"><button class="primary" data-do="done">Done</button><button data-do="cancel">Cancel</button></div>
          </div>`;
      } else {
        const have = new Set(this._zones.map((zone) => zone.name));
        this._mark.innerHTML = `
          <p class="hint">Stand in a spot, then tap its name. Or drag a box on the map.</p>
          <div class="row">
            ${this._config.names.map((name) => `<button data-do="mark" data-name="${escaped(name)}">${have.has(name) ? "Redo " : ""}${escaped(name)}</button>`).join("")}
            <button data-do="mark" data-name="">Somewhere else</button>
          </div>`;
      }
      this._list.innerHTML = this._zones.length
        ? `<table>
            <thead><tr><th>Zone</th><th>Size</th><th></th><th></th></tr></thead>
            <tbody>${this._zones.map((zone, i) => `
              <tr data-row="${i}" class="${i === this._picked ? "picked" : ""}">
                <td><input value="${escaped(zone.name)}" aria-label="Zone name"></td>
                <td class="size">${this._size(zone)}</td>
                <td class="now"></td>
                <td class="last"><button data-do="remove" data-row="${i}" aria-label="Remove ${escaped(zone.name)}">✕</button></td>
              </tr>`).join("")}
            </tbody>
          </table>`
        : `<p class="none">No zones yet.</p>`;
      this._undo.disabled = this._before === null;
      this._saving.disabled = !this._ready;
      this._live();
    }

    _size(zone) {
      const span = (axis) => Math.max(...zone.points.map((p) => p[axis])) - Math.min(...zone.points.map((p) => p[axis]));
      return `${Number((span(0) / this._measure.per).toFixed(1))} × ${this._length(span(1))}`;
    }


    _clicked(event) {
      const button = event.target.closest("button[data-do]");
      if (!button) {
        const row = event.target.closest("tr[data-row]");
        if (row && !event.target.closest("input")) this._pick(Number(row.dataset.row));
        return;
      }
      if (!this._ready) return;
      const act = button.dataset.do;
      if (act === "turn") this._view = { ...this._view, turn: (this._view.turn + 1) % 4 };
      if (act === "mirror") this._view = { ...this._view, mirror: !this._view.mirror };
      if (act === "turn" || act === "mirror") {
        this._keep();
        this._paint();
      }
      if (act === "mark") {
        const name = button.dataset.name || this._unused();
        this._marking = { name, readings: [], ticks: 0 };
        this._picked = null;
        this._paint();
        this._panel();
      }
      if (act === "cancel") {
        this._marking = null;
        this._panel();
      }
      if (act === "done") this._marked();
      if (act === "remove") {
        this._remember();
        this._zones.splice(Number(button.dataset.row), 1);
        this._picked = null;
        this._changed();
        this._paint();
        this._panel();
      }
      if (act === "undo" && this._before !== null) {
        this._zones = JSON.parse(this._before);
        this._before = null;
        this._picked = null;
        this._changed();
        this._paint();
        this._panel();
      }
      if (act === "save") this._save();
    }

    _unused() {
      const have = new Set(this._zones.map((zone) => zone.name));
      let number = this._zones.length + 1;
      while (have.has(`Zone ${number}`)) number += 1;
      return `Zone ${number}`;
    }

    _marked() {
      const { name, readings } = this._marking;
      this._marking = null;
      if (readings.length < 3) {
        this._say("The sensor saw nobody while marking, so nothing was added.", true);
        this._panel();
        return;
      }
      this._remember();
      const zone = { name, points: outline(readings, this._width / 50).map((point) => this._round(this._held(point))) };
      const existing = this._zones.findIndex((other) => other.name === name);
      if (existing >= 0) this._zones[existing] = zone;
      else this._zones.push(zone);
      this._picked = existing >= 0 ? existing : this._zones.length - 1;
      this._changed();
      this._paint();
      this._panel();
    }

    _renamed(event) {
      const row = event.target.closest("tr[data-row]");
      if (!row) return;
      this._zones[Number(row.dataset.row)].name = event.target.value;
      this._changed();
      this._paint();
    }

    _pick(index) {
      this._picked = index;
      this._paint();
      this._list.querySelectorAll("tr[data-row]").forEach((row) => row.classList.toggle("picked", Number(row.dataset.row) === index));
    }


    _point(event) {
      const spot = new DOMPoint(event.clientX, event.clientY).matrixTransform(this._svg.getScreenCTM().inverse());
      return [spot.x, spot.y];
    }

    _held([x, y]) {
      return [Math.min(Math.max(x, -this._width / 2), this._width / 2), Math.min(Math.max(y, 0), this._depth)];
    }

    _radar(point) {
      return fromMap(point, this._view, this._width, this._depth);
    }

    _down(event) {
      if (!this._ready || this._marking) return;
      const from = this._point(event);
      const corner = event.target.closest?.("[data-corner]");
      const zone = event.target.closest?.("[data-zone]");
      if (corner) {
        this._drag = { kind: "corner", corner: Number(corner.dataset.corner), changed: false };
      } else if (zone) {
        const index = Number(zone.dataset.zone);
        this._drag = { kind: "move", from, start: this._zones[index].points.map((p) => [...p]), changed: false };
        if (this._picked !== index) this._pick(index);
      } else {
        this._drag = { kind: "draw", from, to: from };
      }
      this._svg.setPointerCapture(event.pointerId);
      event.preventDefault();
    }

    _move(event) {
      const drag = this._drag;
      if (!drag) return;
      const to = this._point(event);
      if (drag.kind === "draw") {
        drag.to = to;
        this._live();
        return;
      }
      if (!drag.changed) {
        this._remember();
        drag.changed = true;
      }
      const zone = this._zones[this._picked];
      if (drag.kind === "corner") {
        zone.points[drag.corner] = this._held(this._radar(to));
      } else {
        const [from, now] = [this._radar(drag.from), this._radar(to)];
        zone.points = drag.start.map(([x, y]) => this._held([x + now[0] - from[0], y + now[1] - from[1]]));
      }
      this._paint();
    }

    _up(event) {
      const drag = this._drag;
      if (!drag) return;
      this._drag = null;
      if (this._svg.hasPointerCapture(event.pointerId)) this._svg.releasePointerCapture(event.pointerId);
      if (drag.kind === "draw") {
        const [a, b] = [this._held(this._radar(drag.from)), this._held(this._radar(drag.to))];
        const least = this._width / 25;
        if (Math.abs(a[0] - b[0]) >= least && Math.abs(a[1] - b[1]) >= least) {
          this._remember();
          this._zones.push({ name: this._unused(), points: [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]].map((p) => this._round(p)) });
          this._picked = this._zones.length - 1;
          this._changed();
        } else {
          this._picked = null;
        }
      } else if (drag.changed) {
        const zone = this._zones[this._picked];
        zone.points = zone.points.map((p) => this._round(p));
        this._changed();
      }
      this._paint();
      this._panel();
    }
  }

  customElements.define(TAG, ZoneMarkerCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "Zone marker",
    description: "Mark named zones in a radar's view while watching where it sees each person.",
  });
}
