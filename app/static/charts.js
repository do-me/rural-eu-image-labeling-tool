// Minimalist inline SVG charts for the live admin dashboard

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, textContent = null) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (textContent !== null) el.textContent = textContent;
  return el;
}

export function featureAxisColor(code) {
  if (code.startsWith("LC")) return "var(--ax-0)";
  if (code.startsWith("BF")) return "var(--ax-1)";
  if (code.startsWith("AC")) return "var(--ax-2)";
  if (code.startsWith("CM")) return "var(--ax-3)";
  if (code.startsWith("OR")) return "var(--ax-4)";
  return "var(--accent)";
}

function renderEmpty(host, text) {
  const p = document.createElement("p");
  p.className = "empty-note";
  p.textContent = text;
  host.appendChild(p);
}

export function renderHorizontalBarChart(host, rows, options = {}) {
  host.textContent = "";
  if (!rows || rows.length === 0) {
    renderEmpty(host, options.emptyText || "No annotations recorded yet.");
    return;
  }

  const maxVal = Math.max(1, ...rows.map((r) => r.value));
  const labelW = options.labelWidth || 132;
  const maxChars = Math.max(8, Math.floor((labelW - 14) / 6.6));
  const barMaxW = 280;
  const valueW = 96;
  const rowH = 26;
  const padY = 8;
  const width = labelW + barMaxW + valueW;
  const height = padY * 2 + rows.length * rowH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": options.ariaLabel || "Bar chart",
  });

  rows.forEach((row, idx) => {
    const y = padY + idx * rowH;
    const barW = Math.max(2, (row.value / maxVal) * barMaxW);
    const shortLabel = row.label.length > maxChars ? `${row.label.slice(0, maxChars - 1)}...` : row.label;

    svg.appendChild(
      svgEl(
        "text",
        { x: labelW - 8, y: y + 15, "text-anchor": "end", fill: "currentColor", "font-size": "11.5" },
        shortLabel
      )
    );
    svg.appendChild(
      svgEl("rect", { x: labelW, y: y + 4, width: barMaxW, height: 15, rx: 3, fill: "var(--surface-alt)" })
    );
    svg.appendChild(
      svgEl("rect", {
        x: labelW,
        y: y + 4,
        width: barW.toFixed(1),
        height: 15,
        rx: 3,
        fill: row.color || "var(--accent)",
      })
    );
    svg.appendChild(
      svgEl(
        "text",
        {
          x: labelW + barMaxW + 8,
          y: y + 15,
          fill: "var(--muted)",
          "font-size": "11",
          "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
        },
        row.valueText || String(row.value)
      )
    );
  });

  host.appendChild(svg);
}

function appendDailyGridLines(svg, dims, maxVal) {
  const fractions = maxVal <= 1 ? [0, 1] : [0, 0.5, 1];
  for (const frac of fractions) {
    const y = dims.padTop + dims.plotH * (1 - frac);
    svg.appendChild(
      svgEl("line", {
        x1: dims.padLeft,
        y1: y.toFixed(1),
        x2: dims.width - dims.padRight,
        y2: y.toFixed(1),
        stroke: "var(--border)",
        "stroke-dasharray": frac === 0 ? "" : "3 3",
      })
    );
    svg.appendChild(
      svgEl(
        "text",
        { x: dims.padLeft - 6, y: (y + 4).toFixed(1), "text-anchor": "end", fill: "var(--muted)", "font-size": "10.5" },
        String(Math.round(maxVal * frac))
      )
    );
  }
}

export function renderDailyBarChart(host, items) {
  host.textContent = "";
  if (!items || items.length === 0) {
    renderEmpty(host, "No daily activity recorded yet.");
    return;
  }

  const dims = { width: 500, height: 185, padLeft: 36, padRight: 12, padTop: 14, padBottom: 34 };
  dims.plotW = dims.width - dims.padLeft - dims.padRight;
  dims.plotH = dims.height - dims.padTop - dims.padBottom;
  const maxVal = Math.max(1, ...items.map((d) => d.count));

  const svg = svgEl("svg", {
    viewBox: `0 0 ${dims.width} ${dims.height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": "Daily labeling activity",
  });
  appendDailyGridLines(svg, dims, maxVal);

  const step = dims.plotW / items.length;
  const barW = Math.max(4, Math.min(28, step * 0.68));
  const labelStride = Math.max(1, Math.ceil(items.length / 7));

  items.forEach((d, idx) => {
    const h = (d.count / maxVal) * dims.plotH;
    const x = dims.padLeft + idx * step + (step - barW) / 2;
    const y = dims.padTop + (dims.plotH - h);

    const rect = svgEl("rect", {
      x: x.toFixed(1),
      y: y.toFixed(1),
      width: barW.toFixed(1),
      height: Math.max(1, h).toFixed(1),
      rx: 2.5,
      fill: "var(--accent)",
    });
    rect.appendChild(svgEl("title", {}, `${d.date}: ${d.count} labels`));
    svg.appendChild(rect);

    const isLast = idx === items.length - 1;
    const farFromLast = items.length - 1 - idx >= Math.ceil(labelStride / 2);
    if (isLast || (idx % labelStride === 0 && farFromLast)) {
      svg.appendChild(
        svgEl(
          "text",
          {
            x: (x + barW / 2).toFixed(1),
            y: dims.height - 10,
            "text-anchor": "middle",
            fill: "var(--muted)",
            "font-size": "10",
          },
          d.date.slice(5)
        )
      );
    }
  });

  host.appendChild(svg);
}
