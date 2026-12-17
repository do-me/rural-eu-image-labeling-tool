// Interactive wheel-zoom, drag-pan lightbox, and dialog light-dismiss fallback

export function bindDialogLightDismiss() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const isOutside = (e, dlg) => {
    const r = dlg.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
    let downOutside = false;
    dlg.addEventListener("pointerdown", (e) => {
      downOutside = isOutside(e, dlg);
    });
    dlg.addEventListener("pointerup", (e) => {
      if (downOutside && isOutside(e, dlg)) dlg.close();
    });
  }
}

export function createZoomController(elements) {
  const { dialog, title, img, viewport, zoomOutBtn, zoomInBtn, zoomResetBtn, zoomReadout } = elements;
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
  };

  function clampPan() {
    const vp = viewport.getBoundingClientRect();
    const imgW = img.offsetWidth || vp.width;
    const imgH = img.offsetHeight || vp.height;
    const maxX = Math.max(0, (imgW * z.scale - vp.width) / 2 + 40);
    const maxY = Math.max(0, (imgH * z.scale - vp.height) / 2 + 40);
    z.tx = Math.max(-maxX, Math.min(maxX, z.tx));
    z.ty = Math.max(-maxY, Math.min(maxY, z.ty));
  }

  function render() {
    if (z.scale <= 1.001) {
      z.scale = 1;
      z.tx = 0;
      z.ty = 0;
    } else {
      clampPan();
    }
    img.style.transform = `translate(${z.tx.toFixed(1)}px, ${z.ty.toFixed(1)}px) scale(${z.scale.toFixed(3)})`;
    zoomReadout.textContent = `${Math.round(z.scale * 100)}%`;
    zoomOutBtn.disabled = z.scale <= 1;
    zoomInBtn.disabled = z.scale >= 5;
    viewport.classList.toggle("is-zoomed", z.scale > 1);
    viewport.classList.toggle("is-dragging", z.dragging);
  }

  function reset() {
    z.scale = 1;
    z.tx = 0;
    z.ty = 0;
    z.dragging = false;
    z.pointerId = null;
    render();
  }

  function zoomAt(nextScale, clientX, clientY) {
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
    const rect = viewport.getBoundingClientRect();
    zoomAt(z.scale + delta, rect.left + rect.width / 2, rect.top + rect.height / 2);
  }

  function open(url, blindId) {
    if (!url) return;
    title.textContent = `Inspect image: ${blindId}`;
    img.src = url;
    reset();
    dialog.showModal();
  }

  zoomInBtn.addEventListener("click", () => step(0.5));
  zoomOutBtn.addEventListener("click", () => step(-0.5));
  zoomResetBtn.addEventListener("click", reset);

  viewport.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      zoomAt(z.scale * (e.deltaY < 0 ? 1.18 : 1 / 1.18), e.clientX, e.clientY);
    },
    { passive: false }
  );

  viewport.addEventListener("dblclick", (e) => {
    e.preventDefault();
    if (z.scale > 1.05) reset();
    else zoomAt(2.5, e.clientX, e.clientY);
  });

  viewport.addEventListener("pointerdown", (e) => {
    if (z.scale <= 1 || e.button !== 0) return;
    z.dragging = true;
    z.pointerId = e.pointerId;
    z.startX = e.clientX;
    z.startY = e.clientY;
    z.originTx = z.tx;
    z.originTy = z.ty;
    viewport.setPointerCapture(e.pointerId);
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

  dialog.addEventListener("keydown", (e) => {
    if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      step(0.5);
    } else if (e.key === "-" || e.key === "_") {
      e.preventDefault();
      step(-0.5);
    } else if (e.key === "0") {
      e.preventDefault();
      reset();
    }
  });
  dialog.addEventListener("close", reset);

  return { open, reset };
}
