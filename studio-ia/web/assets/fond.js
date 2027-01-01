'use strict';
/* Fond STUDIO-IA : halo violet très discret en haut de page, grain de
   particules à peine visible. Ne gêne jamais la lecture.
   ~25 fps, pause onglet caché, statique si prefers-reduced-motion. */
(function () {
  const canvas = document.getElementById('fond');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const reduit = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let W = 0, H = 0, last = 0, t = 0;
  const particules = Array.from({length: 55}, (_, i) => ({
    x: (i * 137.5) % 1, y: (i * 89.3) % 1, r: 0.8 + (i % 3) * 0.5,
    v: 0.15 + (i % 5) / 12}));
  function taille() {
    const dpr = Math.min(1.5, devicePixelRatio || 1);
    W = innerWidth; H = innerHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  addEventListener('resize', taille); taille();
  function dessiner() {
    ctx.clearRect(0, 0, W, H);
    const cx = W * 0.68, cy = -H * 0.18;
    const halo = ctx.createRadialGradient(cx, cy, 10, cx, cy, H * 0.95);
    halo.addColorStop(0, 'rgba(168,0,255,.22)');
    halo.addColorStop(0.5, 'rgba(25,242,230,.07)');
    halo.addColorStop(1, 'rgba(3,2,8,0)');
    ctx.fillStyle = halo; ctx.fillRect(0, 0, W, H);
    const halo2 = ctx.createRadialGradient(W * 0.12, H * 0.85, 10,
                                           W * 0.12, H * 0.85, H * 0.7);
    halo2.addColorStop(0, 'rgba(255,46,99,.08)');
    halo2.addColorStop(1, 'rgba(3,2,8,0)');
    ctx.fillStyle = halo2; ctx.fillRect(0, 0, W, H);
    for (const p of particules) {
      const y = ((p.y + t / 140000 * p.v) % 1) * H;
      ctx.beginPath(); ctx.arc(p.x * W, y, p.r, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(230,228,255,.20)'; ctx.fill();
    }
  }
  function boucle(now) {
    if (!document.hidden && now - last >= 40) { last = now; t = now; dessiner(); }
    if (!reduit) requestAnimationFrame(boucle);
  }
  if (reduit) { t = 1200; dessiner(); } else requestAnimationFrame(boucle);
})();
