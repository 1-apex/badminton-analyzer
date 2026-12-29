// Canvas drawing shared by the screens. Colours match the CSS variables in styles.css.
import type { CourtLine, Person, Point, Role } from "../types";
import {
  CELL_M,
  COURT_LENGTH,
  COURT_WIDTH,
  NET_Y,
  courtSegments,
  courtToSurface,
  courtView,
  onCourt,
  toSurface,
  type Size,
} from "./geometry";
import type { TrailPoint } from "./history";

export const COLOURS = {
  you: "#ffd23f",
  opponent: "#5cc8ff",
  other: "rgba(190, 198, 205, 0.45)",
  court: "#17382c",
  line: "rgba(232, 238, 235, 0.75)",
  faint: "rgba(232, 238, 235, 0.3)",
  overlayLine: "#5ef2a8",
  ink: "#101214",
};

export const ROLE_LABEL: Record<Role, string> = { me: "You", opponent: "Opponent", other: "Other" };

const colourOf = (role: Role) =>
  role === "me" ? COLOURS.you : role === "opponent" ? COLOURS.opponent : COLOURS.other;

// Halpe26 joint pairs.
const BONES: [number, number][] = [
  [0, 1], [0, 2], [1, 3], [2, 4], [0, 17], [17, 18], [18, 19],
  [18, 5], [18, 6], [5, 7], [7, 9], [6, 8], [8, 10],
  [19, 11], [19, 12], [11, 13], [13, 15], [12, 14], [14, 16],
  [15, 24], [15, 20], [15, 22], [16, 25], [16, 21], [16, 23],
];
const MIN_KEYPOINT_SCORE = 0.3;

/** Matches the backing store to the element's size. Returns the size in CSS pixels. */
export function fitCanvas(canvas: HTMLCanvasElement): Size & { resized: boolean } {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const w = Math.round(width * ratio);
  const h = Math.round(height * ratio);
  const resized = canvas.width !== w || canvas.height !== h;
  if (resized) {
    canvas.width = w;
    canvas.height = h;
  }
  canvas.getContext("2d")?.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { width, height, resized };
}

/** Where the saved rows put you, marked like the foot point on the live view. */
export function drawYou(ctx: CanvasRenderingContext2D, [x, y]: Point, airborne: boolean): void {
  ctx.lineWidth = 3;
  ctx.strokeStyle = COLOURS.you;
  ctx.fillStyle = COLOURS.you;
  ctx.beginPath();
  ctx.arc(x, y, 7, 0, Math.PI * 2);
  if (airborne) ctx.stroke();
  else ctx.fill();
  ctx.font = "600 13px system-ui, sans-serif";
  const width = ctx.measureText(ROLE_LABEL.me).width + 10;
  ctx.fillRect(x - width / 2, y + 11, width, 18);
  ctx.fillStyle = COLOURS.ink;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(ROLE_LABEL.me, x, y + 20);
}

function stroke(ctx: CanvasRenderingContext2D, points: Point[]): void {
  ctx.beginPath();
  points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.stroke();
}

export function tag(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  background: string,
): void {
  ctx.font = "600 12px system-ui, sans-serif";
  const width = ctx.measureText(text).width + 10;
  ctx.fillStyle = background;
  ctx.fillRect(x - width / 2, y - 17, width, 17);
  ctx.fillStyle = COLOURS.ink;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, x, y - 8);
}

export function drawCourtLines(
  ctx: CanvasRenderingContext2D,
  lines: CourtLine[],
  video: Size,
  surface: Size,
): void {
  ctx.strokeStyle = COLOURS.overlayLine;
  ctx.lineWidth = 1.5;
  for (const line of lines) stroke(ctx, line.points.map((p) => toSurface(p, video, surface)));
}

export interface OverlayToggles {
  skeletons: boolean;
  boxes: boolean;
  lines: boolean;
  feet: boolean;
}

export function drawPeople(
  ctx: CanvasRenderingContext2D,
  people: Person[],
  video: Size,
  surface: Size,
  show: OverlayToggles,
  numbered = false,
): void {
  // While picking, only people the engine would accept get a number.
  const candidates = numbered ? people.filter((p) => onCourt(p.court_xy)) : [];
  people.forEach((person) => {
    const colour = colourOf(person.role);
    const [x1, y1] = toSurface([person.box[0], person.box[1]], video, surface);
    const [x2, y2] = toSurface([person.box[2], person.box[3]], video, surface);
    ctx.strokeStyle = colour;
    ctx.lineWidth = person.role === "other" ? 1 : 2;
    if (show.boxes) ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    if (show.skeletons) {
      for (const [a, b] of BONES) {
        const p = person.keypoints[a];
        const q = person.keypoints[b];
        if (!p || !q || p[2] < MIN_KEYPOINT_SCORE || q[2] < MIN_KEYPOINT_SCORE) continue;
        stroke(ctx, [toSurface([p[0], p[1]], video, surface), toSurface([q[0], q[1]], video, surface)]);
      }
    }
    if (show.feet && person.foot_px) {
      const [fx, fy] = toSurface(person.foot_px, video, surface);
      ctx.fillStyle = colour;
      ctx.beginPath();
      ctx.arc(fx, fy, 4, 0, Math.PI * 2);
      if (person.airborne) ctx.stroke();
      else ctx.fill();
    }
    const name = ROLE_LABEL[person.role];
    const number = candidates.indexOf(person) + 1;
    const label = number ? `${number}. ${name}` : name;
    if (person.role !== "other" || number) tag(ctx, label, (x1 + x2) / 2, y1 - 2, colour);
  });
}

export interface MinimapData {
  heat?: number[][] | null;
  trail?: TrailPoint[];
  paths?: Point[][];
  players?: { role: Role; xy: Point }[];
}

export function drawMinimap(ctx: CanvasRenderingContext2D, surface: Size, data: MinimapData): void {
  const view = courtView(surface, 16);
  const at = (x: number, y: number) => courtToSurface(x, y, view);
  ctx.clearRect(0, 0, surface.width, surface.height);

  const [left, top] = at(0, COURT_LENGTH);
  ctx.fillStyle = COLOURS.court;
  ctx.fillRect(left, top, COURT_WIDTH * view.scale, COURT_LENGTH * view.scale);

  if (data.heat) {
    const peak = Math.max(1, ...data.heat.map((row) => Math.max(0, ...row)));
    data.heat.forEach((row, r) => {
      row.forEach((count, c) => {
        const x0 = c * CELL_M;
        const y0 = r * CELL_M;
        if (count <= 0 || x0 >= COURT_WIDTH || y0 >= COURT_LENGTH) return;
        const x1 = Math.min(x0 + CELL_M, COURT_WIDTH);
        const y1 = Math.min(y0 + CELL_M, COURT_LENGTH);
        const [px, py] = at(x0, y1);
        // Square root so that briefly visited cells stay visible next to the busiest one.
        ctx.fillStyle = `rgba(255, 210, 63, ${0.08 + 0.6 * Math.sqrt(count / peak)})`;
        ctx.fillRect(px, py, (x1 - x0) * view.scale, (y1 - y0) * view.scale);
      });
    });
  }

  ctx.lineWidth = 1;
  for (const s of courtSegments()) {
    ctx.strokeStyle = s.faint ? COLOURS.faint : COLOURS.line;
    stroke(ctx, [at(...s.from), at(...s.to)]);
  }
  ctx.strokeStyle = COLOURS.line;
  ctx.setLineDash([4, 3]);
  stroke(ctx, [at(-0.2, NET_Y), at(COURT_WIDTH + 0.2, NET_Y)]);
  ctx.setLineDash([]);

  ctx.strokeStyle = COLOURS.you;
  ctx.lineWidth = 1;
  ctx.globalAlpha = 0.7;
  for (const path of data.paths ?? []) stroke(ctx, path.map(([x, y]) => at(x, y)));
  ctx.globalAlpha = 1;

  const trail = data.trail ?? [];
  ctx.lineWidth = 2;
  for (let i = 1; i < trail.length; i++) {
    const to = trail[i]!;
    if (to.breakBefore) continue;
    ctx.globalAlpha = 0.15 + 0.85 * (i / trail.length);
    stroke(ctx, [at(...trail[i - 1]!.xy), at(...to.xy)]);
  }
  ctx.globalAlpha = 1;

  for (const player of data.players ?? []) {
    const [x, y] = at(...player.xy);
    ctx.fillStyle = colourOf(player.role);
    ctx.beginPath();
    // Shape as well as colour: you are a circle, the opponent a square.
    if (player.role === "me") ctx.arc(x, y, 6, 0, Math.PI * 2);
    else ctx.rect(x - 5, y - 5, 10, 10);
    ctx.fill();
    tag(ctx, ROLE_LABEL[player.role], x, y - 8, colourOf(player.role));
  }
}
