function openQrZoom() {
  const subject = vizSubject();
  if (!subject) return;
  const target = subjectShare(subject) || subjectUrl(subject);
  if (!target || !window.qrcode) return;
  const holder = document.getElementById("qr-zoom");
  holder.innerHTML = qrSvg(target, 8, 4);
  document.getElementById("qr-target-url").textContent = target;
  openLayer("qr-overlay", ".modal-foot .btn", document.activeElement);
}

function closeQrZoom() {
  closeLayer("qr-overlay");
}

function downloadVizQr() {
  const subject = vizSubject();
  if (!subject) return;
  const target = subjectShare(subject) || subjectUrl(subject);
  if (!target || !window.qrcode) return toast("还没有可下载的二维码", false);
  const q = qrcode(0, "M");
  q.addData(target);
  q.make();
  const cell = 8, margin = 3, count = q.getModuleCount();
  const size = (count + margin * 2) * cell;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, size, size);
  ctx.fillStyle = "#000";
  for (let r = 0; r < count; r++) {
    for (let c = 0; c < count; c++) {
      if (q.isDark(r, c)) ctx.fillRect((c + margin) * cell, (r + margin) * cell, cell, cell);
    }
  }
  canvas.toBlob(blob => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    const id = (subject.a && subject.a.id) || (subject.snap && subject.snap.id) || "app";
    link.download = "panweb-qr-" + id + ".png";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1500);
  }, "image/png");
}
