import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const builderModules = process.env.BUILDER_NODE_MODULES;
if (!builderModules) {
  throw new Error("Set BUILDER_NODE_MODULES to scratch node_modules path.");
}
const require = createRequire(import.meta.url);
const { Resvg } = require(path.join(builderModules, "@resvg", "resvg-js"));
const { PNG } = require(path.join(builderModules, "pngjs"));

const iconsDir = path.join(builderModules, "lucide-static", "icons");
const outDir = path.resolve("e:/time-pass/t-8-VR/android-client/app/src/main/assets/ui/icons");
fs.mkdirSync(outDir, { recursive: true });

const ICONS = [
  "wifi", "usb", "sliders-horizontal", "monitor", "play", "pause",
  "skip-back", "skip-forward", "volume-2", "sun", "eye", "keyboard",
  "rotate-ccw", "settings", "check", "x", "chevron-left", "chevron-right",
  "triangle-alert", "battery-warning", "flame", "moon", "coffee", "film",
  "gamepad-2", "compass", "refresh-cw", "captions", "layers", "folder",
  "layout-grid", "tv", "sparkles", "zap", "shield-alert", "maximize-2",
  "minimize-2", "arrow-left", "headphones", "smartphone", "minus", "plus",
  "power", "hand", "home", "search", "app-window", "gauge",
];

function renderAtlas(cellSize, marginPx, strokeWidthSvg) {
  const cols = 8;
  const rows = Math.ceil(ICONS.length / cols);
  const atlasW = cols * cellSize;
  const atlasH = rows * cellSize;
  const innerSize = cellSize - marginPx * 2;
  const atlas = new PNG({ width: atlasW, height: atlasH, colorType: 6 });
  atlas.data.fill(0);

  const rects = {};
  for (let idx = 0; idx < ICONS.length; idx++) {
    const name = ICONS[idx];
    const svgPath = path.join(iconsDir, `${name}.svg`);
    let svg = fs.readFileSync(svgPath, "utf8");
    svg = svg
      .replace(/stroke="currentColor"/g, 'stroke="#ffffff"')
      .replace(/stroke-width="2"/g, `stroke-width="${strokeWidthSvg}"`);

    const rendered = new Resvg(svg, {
      fitTo: { mode: "width", value: innerSize },
      background: "rgba(0,0,0,0)",
    }).render();

    const cellCol = idx % cols;
    const cellRow = Math.floor(idx / cols);
    const ox = cellCol * cellSize + marginPx;
    const oy = cellRow * cellSize + marginPx;

    const src = rendered.pixels;
    const sw = rendered.width;
    const sh = rendered.height;
    for (let y = 0; y < sh && y < innerSize; y++) {
      for (let x = 0; x < sw && x < innerSize; x++) {
        const si = (y * sw + x) * 4;
        const di = ((oy + y) * atlasW + (ox + x)) * 4;
        // White tintable glyph carrying clean smooth alpha (pre-clean zero-alpha RGB to white)
        const a = src[si + 3];
        atlas.data[di] = 255;
        atlas.data[di + 1] = 255;
        atlas.data[di + 2] = 255;
        atlas.data[di + 3] = a;
      }
    }

    rects[name] = {
      x: ox,
      y: oy,
      w: innerSize,
      h: innerSize,
      u0: Number((ox / atlasW).toFixed(6)),
      v0: Number((oy / atlasH).toFixed(6)),
      u1: Number(((ox + innerSize) / atlasW).toFixed(6)),
      v1: Number(((oy + innerSize) / atlasH).toFixed(6)),
    };
  }
  return { atlas, atlasW, atlasH, innerSize, rects };
}

// At 64 px cell (60 px inner), stroke-width="1.6" -> 4.0 px stroke.
const a64 = renderAtlas(64, 2, "1.6");
fs.writeFileSync(path.join(outDir, "lucide-64.png"), PNG.sync.write(a64.atlas));

// At 128 px cell (120 px inner), stroke-width="1.6" -> 8.0 px stroke (thick, clean on 1170 px screen).
const a128 = renderAtlas(128, 4, "1.6");
fs.writeFileSync(path.join(outDir, "lucide-128.png"), PNG.sync.write(a128.atlas));

const meta = {
  size64: { width: a64.atlasW, height: a64.atlasH, iconPx: a64.innerSize, icons: a64.rects },
  size128: { width: a128.atlasW, height: a128.atlasH, iconPx: a128.innerSize, icons: a128.rects },
};
fs.writeFileSync(path.join(outDir, "lucide.json"), JSON.stringify(meta, null, 2));
console.log(`Built ${ICONS.length} Lucide icons -> 64px (${a64.atlasW}x${a64.atlasH}) & 128px (${a128.atlasW}x${a128.atlasH})`);
