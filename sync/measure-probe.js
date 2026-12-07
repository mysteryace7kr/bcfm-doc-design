/* 채움률 측정 프로브. measure.sh 가 템플릿 사본에 끼워 넣는다.
 * 결과를 <pre id="__measure"> 에 JSON 으로 적으면 --dump-dom 이 그대로 뱉는다. */
(function () {
  const MM = 3.779527559; // 1mm @96dpi

  function measure() {
    const dp = document.querySelector('doc-page');
    const pages = [...document.querySelectorAll('doc-page > section.page')];
    if (!dp || !pages.length) return { error: 'section.page 를 못 찾았다' };

    const cs = getComputedStyle(dp);
    const fs = parseFloat(cs.fontSize);
    const lh = parseFloat(cs.lineHeight);

    const out = pages.map((p, i) => {
      const body = p.querySelector('.body');
      if (!body) return { page: i + 1, error: '.body 없음' };
      const br = body.getBoundingClientRect();
      const kids = [...body.children];
      const last = kids[kids.length - 1];
      const used = last ? last.getBoundingClientRect().bottom - br.top : 0;
      // 쪽별 줄간 — 서식의 「채움 맞춤」이 쪽마다 다른 줄간을 적을 수 있다
      const plh = parseFloat(getComputedStyle(p).lineHeight) || lh;
      return {
        page: i + 1,
        boxPx: +br.height.toFixed(1),
        usedPx: +used.toFixed(1),
        fillPct: +((used / br.height) * 100).toFixed(1),
        leftPx: +(br.height - used).toFixed(1),
        leftMm: +((br.height - used) / MM).toFixed(0),
        lineHeightPx: +plh.toFixed(2),
        lineRatio: +(plh / fs).toFixed(2),
        gap: +(parseFloat(p.style.getPropertyValue('--gap')) || 1).toFixed(2),
        usedLines: +(used / plh).toFixed(1),
        overflow: used > br.height + 0.5,
      };
    });

    const box = out[0].boxPx;
    return {
      pageCount: pages.length,
      fontSizePx: fs,
      lineHeightPx: +lh.toFixed(2),
      bodyBoxPx: box,
      linesPerPage: +(box / lh).toFixed(1),
      target95Lines: +((box * 0.95) / lh).toFixed(1),
      pages: out,
    };
  }

  function emit() {
    const pre = document.createElement('pre');
    pre.id = '__measure';
    pre.textContent = JSON.stringify(measure());
    document.body.appendChild(pre);
  }

  /* <x-dc> 컴파일 → doc-page 업그레이드 → 슬롯 배치까지가 비동기라
   * rAF 두 번으로는 이른 경우가 있다. 지면이 실제로 잡힐 때까지 폴링한다. */
  /* requestAnimationFrame 은 쓰지 않는다 — 맥 헤드리스 크롬에서는 화면 갱신 신호가 없어
   * 영영 불리지 않는다(2026-12-07 확인, 이 때문에 결과 없이 「측정 실패」가 났다). */
  let tries = 0;
  function poll() {
    const ready =
      document.querySelector('doc-page > section.page') &&
      document.querySelector('doc-page > section.page .body');
    if (ready) {
      const box = document
        .querySelector('doc-page > section.page')
        .getBoundingClientRect();
      // 서식의 「채움 맞춤」(자동 95%)이 쪽별 줄간을 다 적을 때까지 기다린다
      // (data-fill 이 붙는다). 맞춤이 없는 문서는 약 2초 뒤 그대로 잰다.
      const fitted = document.querySelector('doc-page > section.page[data-fill]');
      // 그림이 다 떠야 높이가 맞다. 서식은 그림이 뜰 때마다 다시 맞추므로 조금 뒤에 잰다.
      const imgs = [...document.images].every(im => im.complete) || tries > 120;
      if (box.height > 0 && (fitted || tries > 60) && imgs) return setTimeout(emit, 80);
    }
    if (++tries > 150) return emit(); // 약 5초 — 실패해도 이유를 남긴다
    setTimeout(poll, 33);
  }
  poll();
})();
