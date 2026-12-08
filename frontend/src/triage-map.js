import { blockLocations, recordLocations, tractShapes } from "./map-data.js";

/** @typedef {import("./agent.js").Brief} Brief */
/** @typedef {[number, number]} Coordinates */
/** @typedef {{lat: number, lng: number}} MapPosition */
/** @typedef {{id: string, kind: "open" | "critical" | "decoy", detail: string, block?: string, location?: Coordinates, precision?: string}} MapPin */
/** @typedef {HTMLElement & { tilt: number, flyCameraTo: (options: {endCamera: object, durationMillis: number}) => void }} GoogleMap */
/** @typedef {{Map3DElement: new (options: object) => GoogleMap, Marker3DInteractiveElement: new (options: object) => HTMLElement, Polygon3DElement: new (options: object) => HTMLElement}} Maps3D */
/** @typedef {Window & { google?: { maps: { importLibrary: (name: string) => Promise<unknown> } }, initHousingMap?: () => void, gm_authFailure?: () => void }} MapsWindow */

const cityCenter = /** @type {Coordinates} */ ([40.7128, -74.006]);
const colors = { open: "#2a68bc", critical: "#c23d33", decoy: "#aa630e" };
const currency = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const numeric = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

/** @param {string} block */
function blockKey(block) {
  return block.toLowerCase().replace(/[^a-z0-9 ]/g, "").replace(/\bblock of /g, "block ").replace(/\s+/g, " ").trim();
}

/** @param {string} block */
function blockLocation(block) {
  const key = blockKey(block);
  return Object.hasOwn(blockLocations, key) ? blockLocations[key] : undefined;
}

/** @param {Coordinates} point @returns {MapPosition} */
function position([lat, lng]) {
  return { lat, lng };
}

/** @param {string} id */
function element(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error("Missing map element: " + id);
  return node;
}

/** @param {MapPin} pin */
function pinLabel(pin) {
  return (pin.kind === "decoy" ? "Rejected record" : "Open 311") + " · " + pin.id;
}

/** @param {Brief} brief @returns {MapPin[]} */
function readPins(brief) {
  return [
    ...brief.complaints.map(({ id, block, title, violationClass, inspectionStatus }) => ({
      id, block, kind: /** @type {"open" | "critical"} */ (/^(?:class )?c$/i.test(violationClass ?? "") ? "critical" : "open"),
      detail: [title, violationClass, inspectionStatus].filter(Boolean).join(" · "),
    })),
    ...brief.excluded.map(({ id, block, reason, isPlantedDecoy }) => ({
      id, block, kind: /** @type {const} */ ("decoy"),
      detail: (isPlantedDecoy ? "Planted test record · " : "") + reason,
    })),
  ].map((pin) => {
    const entry = Object.hasOwn(recordLocations, pin.id) ? recordLocations[pin.id] : undefined;
    const fallback = pin.block ? blockLocation(pin.block) : undefined;
    if (entry) return { ...pin, location: entry.point, precision: entry.precision };
    return { ...pin, location: fallback, precision: fallback ? "block" : undefined };
  });
}

/** @param {string} apiKey @returns {Promise<{components: Maps3D, PinElement: new(options: object) => HTMLElement}>} */
async function loadGoogleMaps(apiKey) {
  const mapsWindow = /** @type {MapsWindow} */ (window);
  if (!mapsWindow.google?.maps?.importLibrary) {
    await new Promise((resolve, reject) => {
      const url = new URL("https://maps.googleapis.com/maps/api/js");
      url.search = new URLSearchParams({ key: apiKey, v: "weekly", loading: "async", callback: "initHousingMap", auth_referrer_policy: "origin" }).toString();
      const script = document.createElement("script");
      const timer = window.setTimeout(() => fail(new Error("Maps script timed out.")), 8000);
      /** @param {Error} error */
      function fail(error) {
        window.clearTimeout(timer);
        script.remove();
        reject(error);
      }
      mapsWindow.initHousingMap = () => {
        window.clearTimeout(timer);
        resolve(undefined);
      };
      mapsWindow.gm_authFailure = () => fail(new Error("Maps authentication failed."));
      script.src = url.href;
      script.async = true;
      script.addEventListener("error", () => fail(new Error("Maps script failed to load.")), { once: true });
      document.head.append(script);
    });
  }
  const maps = mapsWindow.google?.maps;
  if (!maps?.importLibrary) throw new Error("Maps libraries unavailable.");
  const [components, marker] = await Promise.all([maps.importLibrary("maps3d"), maps.importLibrary("marker")]);
  const { PinElement } = /** @type {{ PinElement: new(options: object) => HTMLElement }} */ (marker);
  return { components: /** @type {Maps3D} */ (components), PinElement };
}

/**
 * Draw isometric streets and illustrative massing over the geographic map plane.
 * @param {CanvasRenderingContext2D} ctx
 * @param {(east: number, south: number, height?: number) => [number, number]} project
 * @param {boolean} dark
 */
function drawBlocks(ctx, project, dark) {
  const side = dark ? "#293b47" : "#cad5df";
  const face = dark ? "#3c515d" : "#e6edf2";
  const roof = dark ? "#506674" : "#f8fafc";
  const road = dark ? "#2a3947" : "#d7e0e8";
  /** @param {[number, number][]} path @param {string} fill */
  function shape(path, fill) {
    ctx.beginPath();
    ctx.moveTo(...path[0]);
    for (const point of path.slice(1)) ctx.lineTo(...point);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
  }
  shape([project(-1, -1), project(1, -1), project(1, 1), project(-1, 1)], dark ? "#24333f" : "#e9eff4");
  ctx.strokeStyle = road;
  for (let i = -1; i <= 1.01; i += .2) {
    ctx.beginPath();
    ctx.moveTo(...project(-1, i));
    ctx.lineTo(...project(1, i));
    ctx.moveTo(...project(i, -1));
    ctx.lineTo(...project(i, 1));
    ctx.stroke();
  }
  const blocks = [];
  for (let east = 0; east < 9; east += 1) {
    for (let south = 0; south < 9; south += 1) {
      if ((east * 7 + south * 3) % 11 < 2) continue;
      blocks.push({ east, south, height: 5 + ((east * 31 + south * 17) % 19) });
    }
  }
  blocks.sort((a, b) => a.east + a.south - b.east - b.south);
  for (const block of blocks) {
    const e = -.9 + block.east * .2;
    const s = -.9 + block.south * .2;
    const d = .105;
    const h = block.height;
    const top = [project(e, s, h), project(e + d, s, h), project(e + d, s + d, h), project(e, s + d, h)];
    shape([top[3], top[2], project(e + d, s + d), project(e, s + d)], face);
    shape([top[2], top[1], project(e + d, s), project(e + d, s + d)], side);
    shape(top, roof);
  }
}

/** @param {(recordId: string) => void} onSelect */
export function createTriageMap(onSelect) {
  const canvas = /** @type {HTMLCanvasElement} */ (element("map-canvas"));
  const mapView = element("map-view");
  const googleView = element("map-google");
  const markers = element("map-pins");
  const caption = element("map-caption");
  const inspector = element("map-inspector");
  const stats = element("map-stats");
  const neighborhoodLink = /** @type {HTMLAnchorElement} */ (element("neighborhood-map-link"));
  const showOpen = /** @type {HTMLInputElement} */ (element("map-open"));
  const showDecoys = /** @type {HTMLInputElement} */ (element("map-decoys"));
  const showTract = /** @type {HTMLInputElement} */ (element("map-tract"));
  const tilt = /** @type {HTMLInputElement} */ (element("map-tilt"));
  /** @type {Brief | null} */
  let active = null;
  /** @type {MapPin[]} */
  let records = [];
  /** @type {string | null} */
  let selected = null;
  /** @type {GoogleMap | undefined} */
  let googleMap;
  /** @type {Awaited<ReturnType<typeof loadGoogleMaps>> | undefined} */
  let googleComponents;
  /** @type {URL | undefined} */
  let neighborhoodUrl;
  let loadedMapConfig = false;

  const visiblePins = () => records.filter((pin) => pin.location && (pin.kind === "decoy" ? showDecoys.checked : showOpen.checked));
  const tract = () => active?.tractGeoid && Object.hasOwn(tractShapes, active.tractGeoid) ? tractShapes[active.tractGeoid] : undefined;
  const caseLocation = () => {
    const address = active?.block ? blockLocation(active.block) : undefined;
    const openBlock = records.find(pin => pin.kind !== "decoy" && pin.precision === "block")?.location;
    const block = address ?? openBlock;
    if (block) return { point: block, label: "Approximate case block" };
    const tractCenter = tract()?.center ?? records.find(pin => pin.kind !== "decoy")?.location;
    if (tractCenter) return { point: tractCenter, label: "Approximate tract center" };
  };
  const center = () => caseLocation()?.point ?? cityCenter;
  const selectedPin = () => records.find((pin) => pin.id === selected);

  function renderNeighborhoodLink() {
    neighborhoodLink.hidden = !active || !neighborhoodUrl;
    if (neighborhoodLink.hidden || !neighborhoodUrl) {
      neighborhoodLink.removeAttribute("href");
      return;
    }
    const url = new URL(neighborhoodUrl);
    const location = caseLocation();
    if (location) {
      url.searchParams.set("lat", String(location.point[0]));
      url.searchParams.set("lon", String(location.point[1]));
      url.searchParams.set("label", location.label);
      url.searchParams.set("pins", "1");
    }
    neighborhoodLink.href = url.href;
  }

  function renderInspector() {
    const pin = selectedPin();
    inspector.replaceChildren();
    if (!pin) {
      inspector.textContent = records.length ? "Select a pin or evidence record to inspect it." : "Locations appear when evidence is available.";
      return;
    }
    const label = document.createElement("strong");
    label.textContent = pinLabel(pin);
    const details = document.createElement("p");
    details.textContent = [pin.block, pin.detail, pin.precision === "tract" ? "Shown at recorded tract center" :
      pin.precision === "block" ? "Approximate 100-block location" : "Mapped position unavailable"].filter(Boolean).join(" · ");
    inspector.append(label, details);
  }

  function renderStats() {
    const data = active?.tractMetrics;
    stats.replaceChildren();
    if (!data) {
      stats.textContent = "Tract statistics appear when the agent finds a match.";
      return;
    }
    const values = [
      [data.burdenPct, "ACS rent burden", (/** @type {number} */ value) => numeric.format(value) + "%"],
      [data.medianRent, "ACS median rent", currency.format],
      [data.openCount, "NYC open 311", numeric.format],
      [data.modeledFilings, "[Modeled] annual filings", numeric.format],
    ];
    for (const [value, label, format] of /** @type {[number | undefined, string, (value: number) => string][]} */ (values)) {
      if (typeof value !== "number" || !Number.isFinite(value)) continue;
      const metric = document.createElement("span");
      const result = document.createElement("strong");
      result.textContent = format(value);
      metric.append(result, " " + label);
      stats.append(metric);
    }
    if (!stats.childElementCount) stats.textContent = "Tract statistics unavailable.";
  }

  function drawCanvas() {
    const { width, height } = mapView.getBoundingClientRect();
    if (!width || !height) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    const dark = document.documentElement.dataset.theme === "dark";
    const platformColor = dark ? "#182431" : "#f0f5f8";
    ctx.fillStyle = platformColor;
    ctx.fillRect(0, 0, width, height);
    const angle = Number(tilt.value) * Math.PI / 180;
    const scale = Math.min(width * .23, height * .48);
    /** @param {number} east @param {number} south @param {number} [buildingHeight] @returns {[number, number]} */
    const project = (east, south, buildingHeight = 0) => [
      width / 2 + (east - south) * scale,
      height * .55 + (east + south) * scale * Math.cos(angle) * .58 - buildingHeight * Math.sin(angle),
    ];
    const base = selectedPin()?.location ?? center();
    const outlines = showTract.checked ? tract()?.outlines ?? [] : [];
    const pins = visiblePins();
    const locations = [...pins.filter((pin) => pin.location).map((pin) => /** @type {Coordinates} */ (pin.location)), ...outlines.flat()];
    const range = Math.max(.002, ...locations.map(([lat, lng]) => Math.max(Math.abs(lat - base[0]), Math.abs(lng - base[1]) * .76)));
    /** @param {Coordinates} point */
    const offset = ([lat, lng]) => /** @type {Coordinates} */ ([(lng - base[1]) * .76 / range * .83, (base[0] - lat) / range * .83]);

    drawBlocks(ctx, project, dark);
    for (const ring of outlines) {
      ctx.beginPath();
      ctx.moveTo(...project(...offset(ring[0])));
      for (const point of ring.slice(1)) ctx.lineTo(...project(...offset(point)));
      ctx.closePath();
      ctx.fillStyle = dark ? "#297bc23d" : "#3480c549";
      ctx.strokeStyle = dark ? "#8fc9ff" : "#2764ad";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 3]);
      ctx.fill();
      ctx.stroke();
      ctx.setLineDash([]);
    }

    const positions = new Map();
    const visible = new Set(pins.map((pin) => pin.id));
    for (const child of Array.from(markers.children)) {
      if (child instanceof HTMLButtonElement && !visible.has(child.dataset.recordId ?? "")) child.remove();
    }
    const existing = new Map(Array.from(markers.querySelectorAll("button")).map((button) => [button.dataset.recordId, button]));
    for (const pin of pins) {
      if (!pin.location) continue;
      const [x, y] = project(...offset(pin.location), 15);
      const key = pin.location.join(",");
      const overlap = positions.get(key) ?? 0;
      positions.set(key, overlap + 1);
      const direction = (overlap % 2 ? 1 : -1);
      const shift = direction * Math.ceil(overlap / 2) * 15;
      let button = existing.get(pin.id);
      if (!button) {
        button = document.createElement("button");
        button.type = "button";
        button.dataset.recordId = pin.id;
        button.className = "map-pin " + pin.kind;
        button.setAttribute("aria-label", pinLabel(pin));
        button.title = pinLabel(pin);
        button.addEventListener("click", () => choosePin(pin.id));
        markers.append(button);
      }
      button.style.left = Math.max(12, Math.min(width - 12, x + shift)) + "px";
      button.style.top = Math.max(12, Math.min(height - 12, y - Math.abs(shift) * .2)) + "px";
      button.setAttribute("aria-pressed", String(selected === pin.id));
    }
  }

  function renderGoogle() {
    if (!googleMap || !googleComponents) return;
    const { components, PinElement } = googleComponents;
    const polygons = showTract.checked ? tract()?.outlines ?? [] : [];
    const overlays = polygons.map((ring) => new components.Polygon3DElement({
      path: ring.map(position), altitudeMode: "CLAMP_TO_GROUND",
      fillColor: "#347fc749", strokeColor: "#2873ba", strokeWidth: 2,
    }));
    const markers3D = visiblePins().flatMap((pin) => {
      if (!pin.location) return [];
      const marker = new components.Marker3DInteractiveElement({
        position: position(pin.location), altitudeMode: "RELATIVE_TO_GROUND",
        drawsWhenOccluded: true, label: pin.id, title: pinLabel(pin),
        zIndex: pin.id === selected ? 100 : 0,
      });
      marker.append(new PinElement({ background: colors[pin.kind], borderColor: "#ffffff", glyphColor: "#ffffff", scale: selected === pin.id ? 1.25 : 1 }));
      marker.addEventListener("gmp-click", () => choosePin(pin.id));
      return [marker];
    });
    googleMap.replaceChildren(...overlays, ...markers3D);
    googleMap.tilt = Number(tilt.value);
  }

  function render() {
    canvas.hidden = markers.hidden = Boolean(googleMap);
    googleView.hidden = !googleMap;
    caption.textContent = googleMap
      ? "Google Maps 3D · Locations are approximate block or tract positions."
      : "Isometric schematic · Buildings are illustrative. Pins show approximate block or tract positions.";
    if (googleMap) renderGoogle();
    else drawCanvas();
    renderInspector();
  }

  /** @param {Coordinates} point @param {number} range */
  function moveCamera(point, range) {
    googleMap?.flyCameraTo({
      endCamera: { center: position(point), range, tilt: Number(tilt.value) },
      durationMillis: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 900,
    });
  }

  /** @param {string | null} id */
  function select(id) {
    selected = id;
    const pin = selectedPin();
    if (pin?.kind === "decoy") showDecoys.checked = true;
    else if (pin) showOpen.checked = true;
    render();
    if (pin?.location) moveCamera(pin.location, 900);
  }

  /** @param {string} id */
  function choosePin(id) {
    select(id);
    onSelect(id);
  }

  async function loadMapConfig() {
    if (loadedMapConfig) return;
    loadedMapConfig = true;
    try {
      const response = await fetch("/api/map-config", { signal: AbortSignal.timeout(4000) });
      if (!response.ok) return;
      const { apiKey, neighborhoodMapUrl } = await response.json();
      if (typeof neighborhoodMapUrl === "string" && URL.canParse(neighborhoodMapUrl)) {
        const url = new URL(neighborhoodMapUrl);
        if (url.protocol === "https:" && !url.username && !url.password) {
          neighborhoodUrl = url;
          renderNeighborhoodLink();
        }
      }
      if (typeof apiKey !== "string" || !apiKey) return;
      googleComponents = await loadGoogleMaps(apiKey);
      const target = selectedPin()?.location ?? center();
      googleMap = new googleComponents.components.Map3DElement({
        mode: "HYBRID", center: position(target), range: target === cityCenter ? 18000 : 1300,
        tilt: Number(tilt.value), description: "Three-dimensional map of the NYC housing evidence area",
      });
      const fallback = () => {
        googleMap = undefined;
        googleView.replaceChildren();
        if (active) render();
      };
      /** @type {MapsWindow} */ (window).gm_authFailure = fallback;
      googleMap.addEventListener("gmp-error", fallback, { once: true });
      googleView.append(googleMap);
      if (active) render();
    } catch {
      googleMap = undefined;
      if (active) render();
    }
  }

  for (const control of [showOpen, showDecoys, showTract, tilt]) {
    control.addEventListener("input", () => { if (active) render(); });
  }
  new ResizeObserver(() => { if (active && !googleMap) drawCanvas(); }).observe(mapView);
  new MutationObserver(() => { if (active && !googleMap) drawCanvas(); })
    .observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  return {
    /** @param {Brief} brief */
    update(brief) {
      const locationChanged = !active || active.block !== brief.block || active.tractGeoid !== brief.tractGeoid;
      active = brief;
      records = readPins(brief);
      if (!selectedPin()) selected = null;
      render();
      renderStats();
      renderNeighborhoodLink();
      if (locationChanged) moveCamera(center(), center() === cityCenter ? 18000 : 1300);
      void loadMapConfig();
    },
    select,
    reset() {
      active = null;
      records = [];
      selected = null;
      renderNeighborhoodLink();
      markers.replaceChildren();
      if (googleMap) googleMap.replaceChildren();
    },
  };
}
