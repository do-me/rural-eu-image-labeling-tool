// Inline photograph zoom-and-pan stage with smart panel-resize scaling (zero modal popover)

function computeDisplayMaxBounds(natW, natH) {
  if (!natW || !natH) return null;
  // Scale small archive thumbnails smoothly up to 2x (capped at 1024px) without overzooming;
  // keep large high-resolution photos at their full original pixel dimensions.
  const maxDim = Math.max(natW, natH);
  const scaleCap = maxDim < 1024 ? Math.min(2, 1024 / maxDim) : 1;
  return { maxW: Math.round(natW * scaleCap), maxH: Math.round(natH * scaleCap) };
}

function getRenderedImageBox(viewport, img) {
  const vp = viewport.getBoundingClientRect();
  const boxW = img.clientWidth || vp.width;
  const boxH = img.clientHeight || vp.height;
  const natW = img.naturalWidth || boxW || 1;
  const natH = img.naturalHeight || boxH || 1;
  const aspect = natW / natH;
  if (boxW / Math.max(boxH, 1) > aspect) {
    return { vpW: vp.width, vpH: vp.height, fitW: boxH * aspect, fitH: boxH };
  }
  return { vpW: vp.width, vpH: vp.height, fitW: boxW, fitH: boxW / aspect };
}

function clampInlinePan(z, viewport, img) {
  const { vpW, vpH, fitW, fitH } = getRenderedImageBox(viewport, img);
  const maxX = Math.max(0, (fitW * z.scale - vpW) / 2 + 48);
  const maxY = Math.max(0, (fitH * z.scale - vpH) / 2 + 48);
  z.tx = Math.max(-maxX, Math.min(maxX, z.tx));
  z.ty = Math.max(-maxY, Math.min(maxY, z.ty));
}

function bindInlinePointerPan(z, viewport, render) {
  viewport.addEventListener("pointerdown", (e) => {
    if (z.scale <= 1 || e.button !== 0) return;
    z.dragging = true;
    z.pointerId = e.pointerId;
    z.startX = e.clientX;
    z.startY = e.clientY;
    z.originTx = z.tx;
    z.originTy = z.ty;
    try {
      viewport.setPointerCapture(e.pointerId);
    } catch {
      // Ignore synthetic pointer captures
    }
    render();
  });

  viewport.addEventListener("pointermove", (e) => {
    if (!z.dragging || e.pointerId !== z.pointerId) return;
    z.tx = z.originTx + (e.clientX - z.startX);
    z.ty = z.originTy + (e.clientY - z.startY);
    render();
  });

  const endDrag = (e) => {
    if (!z.dragging || e.pointerId !== z.pointerId) return;
    z.dragging = false;
    z.pointerId = null;
    render();
  };
  viewport.addEventListener("pointerup", endDrag);
  viewport.addEventListener("pointercancel", endDrag);
  viewport.addEventListener("lostpointercapture", endDrag);
}

function applyNaturalFitBounds(img) {
  const bounds = computeDisplayMaxBounds(img.naturalWidth, img.naturalHeight);
  if (!bounds) {
    img.style.removeProperty("max-inline-size");
    img.style.removeProperty("max-block-size");
    return;
  }
  img.style.maxInlineSize = `${bounds.maxW}px`;
  img.style.maxBlockSize = `${bounds.maxH}px`;
}

function bindInlineZoomInputs(elements, z, actions) {
  const { viewport, img, zoomInBtn, zoomOutBtn, zoomResetBtn } = elements;
  img.addEventListener("load", () => {
    applyNaturalFitBounds(img);
    actions.reset();
  });

  zoomInBtn?.addEventListener("click", () => actions.step(0.5));
  zoomOutBtn?.addEventListener("click", () => actions.step(-0.5));
  zoomResetBtn?.addEventListener("click", actions.reset);

  viewport.addEventListener(
    "wheel",
    (e) => {
      if (!z.enabled || e.deltaY === 0) return;
      e.preventDefault();
      const clampedDelta = Math.max(-120, Math.min(120, e.deltaY));
      const factor = Math.exp(-clampedDelta * 0.0028);
      actions.zoomAt(z.scale * factor, e.clientX, e.clientY);
    },
    { passive: false }
  );

  viewport.addEventListener("dblclick", (e) => {
    if (!z.enabled) return;
    e.preventDefault();
    if (z.scale > 1.05) actions.reset();
    else actions.zoomAt(2.5, e.clientX, e.clientY);
  });

  viewport.addEventListener("keydown", (e) => {
    if (!z.enabled || z.scale <= 1 || e.altKey || e.ctrlKey || e.metaKey) return;
    const stepPx = 48;
    if (e.key === "ArrowLeft") z.tx += stepPx;
    else if (e.key === "ArrowRight") z.tx -= stepPx;
    else if (e.key === "ArrowUp") z.ty += stepPx;
    else if (e.key === "ArrowDown") z.ty -= stepPx;
    else return;
    e.preventDefault();
    actions.render();
  });

  bindInlinePointerPan(z, viewport, actions.render);

  if (typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(() => {
      if (z.scale > 1) actions.render();
    });
    ro.observe(viewport);
  }
}

export function createInlinePhotoController(elements) {
  const { viewport, img, zoomInBtn, zoomOutBtn, zoomResetBtn } = elements;
  const z = {
    scale: 1,
    tx: 0,
    ty: 0,
    dragging: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    originTx: 0,
    originTy: 0,
    enabled: false,
  };

  function render() {
    if (!z.enabled || z.scale <= 1.001) {
      z.scale = 1;
      z.tx = 0;
      z.ty = 0;
    } else {
      clampInlinePan(z, viewport, img);
    }
    img.style.transform = `translate(${z.tx.toFixed(1)}px, ${z.ty.toFixed(1)}px) scale(${z.scale.toFixed(3)})`;
    if (zoomResetBtn) {
      zoomResetBtn.textContent = `${Math.round(z.scale * 100)}%`;
      zoomResetBtn.disabled = !z.enabled || z.scale <= 1;
    }
    if (zoomOutBtn) zoomOutBtn.disabled = !z.enabled || z.scale <= 1;
    if (zoomInBtn) zoomInBtn.disabled = !z.enabled || z.scale >= 5;
    viewport.classList.toggle("is-zoomed", z.enabled && z.scale > 1);
    viewport.classList.toggle("is-dragging", z.dragging);
    viewport.classList.toggle("is-empty", !z.enabled);
  }

  function reset() {
    z.scale = 1;
    z.tx = 0;
    z.ty = 0;
    z.dragging = false;
    z.pointerId = null;
    render();
  }

  function setEnabled(flag) {
    z.enabled = Boolean(flag);
    if (!z.enabled) {
      img.style.removeProperty("max-inline-size");
      img.style.removeProperty("max-block-size");
    } else if (img.complete && img.naturalWidth > 0) {
      applyNaturalFitBounds(img);
    } else {
      img.style.removeProperty("max-inline-size");
      img.style.removeProperty("max-block-size");
    }
    reset();
  }

  function zoomAt(nextScale, clientX, clientY) {
    if (!z.enabled) return;
    const clamped = Math.max(1, Math.min(5, nextScale));
    const prev = z.scale;
    if (Math.abs(clamped - prev) < 0.001) return;
    if (clamped <= 1) {
      reset();
      return;
    }
    const rect = viewport.getBoundingClientRect();
    const cx = clientX - (rect.left + rect.width / 2);
    const cy = clientY - (rect.top + rect.height / 2);
    const ratio = clamped / prev;
    z.tx = cx - (cx - z.tx) * ratio;
    z.ty = cy - (cy - z.ty) * ratio;
    z.scale = clamped;
    render();
  }

  function step(delta) {
    if (!z.enabled) return;
    const rect = viewport.getBoundingClientRect();
    zoomAt(z.scale + delta, rect.left + rect.width / 2, rect.top + rect.height / 2);
  }

  bindInlineZoomInputs(elements, z, { render, reset, step, zoomAt });
  return { reset, setEnabled, step, render };
}
