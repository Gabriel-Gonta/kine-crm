() => {
  const monthMap = {
    janvier: 0, fevrier: 1, 'février': 1, mars: 2, avril: 3, mai: 4, juin: 5,
    juillet: 6, aout: 7, 'août': 7, septembre: 8, octobre: 9, novembre: 10, decembre: 11, 'décembre': 11
  };
  const moisRe = 'janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre';
  const bodyText = document.body ? document.body.innerText : '';
  let year = new Date().getFullYear();
  let endMonth = new Date().getMonth(); // 0-indexed
  let startDay = null;
  let endDay = null;
  let crossMonth = false;

  // "28 septembre - 4 octobre 2026"
  const rangeNamed = bodyText.match(
    new RegExp('(\\d{1,2})\\s+(' + moisRe + ')\\s*[-–]\\s*(\\d{1,2})\\s+(' + moisRe + ')\\s+(\\d{4})', 'i')
  );
  // "28 - 4 octobre 2026" (mois = fin de plage ; si start>end → mois précédent)
  const rangeShort = bodyText.match(
    new RegExp('(\\d{1,2})\\s*[-–]\\s*(\\d{1,2})\\s+(' + moisRe + ')\\s+(\\d{4})', 'i')
  );

  const foundDays = [];
  if (rangeNamed) {
    startDay = parseInt(rangeNamed[1], 10);
    endDay = parseInt(rangeNamed[3], 10);
    const mStart = monthMap[rangeNamed[2].toLowerCase()];
    const mEnd = monthMap[rangeNamed[4].toLowerCase()];
    year = parseInt(rangeNamed[5], 10);
    endMonth = mEnd != null ? mEnd : endMonth;
    crossMonth = mStart != null && mEnd != null && mStart !== mEnd;
    for (let i = 0; i < 7; i++) foundDays.push(startDay + i); // indicative only
  } else if (rangeShort) {
    startDay = parseInt(rangeShort[1], 10);
    endDay = parseInt(rangeShort[2], 10);
    const key = rangeShort[3].toLowerCase();
    if (monthMap[key] != null) endMonth = monthMap[key];
    year = parseInt(rangeShort[4], 10);
    crossMonth = startDay > endDay;
    for (let i = 0; i < 7; i++) foundDays.push(startDay + i);
  } else {
    const dayRe = /\b(lun|mar|mer|jeu|ven|sam|dim)[.\s]*(\d{1,2})\b/gi;
    let m;
    while ((m = dayRe.exec(bodyText)) && foundDays.length < 7) {
      foundDays.push(parseInt(m[2], 10));
    }
    if (foundDays.length >= 2) {
      startDay = foundDays[0];
      endDay = foundDays[foundDays.length - 1];
      crossMonth = startDay > endDay;
    }
    const ym = bodyText.match(new RegExp('(' + moisRe + ')\\s+(\\d{4})', 'i'));
    if (ym) {
      const key = ym[1].toLowerCase();
      if (monthMap[key] != null) endMonth = monthMap[key];
      year = parseInt(ym[2], 10);
    }
  }

  function dayNumToIso(dayNum) {
    let y = year;
    let m = endMonth;
    if (crossMonth && startDay != null && dayNum >= startDay) {
      // Jours de fin de mois précédent (ex. 28/29/30 avant le 1er octobre)
      m = endMonth === 0 ? 11 : endMonth - 1;
      y = endMonth === 0 ? year - 1 : year;
    }
    const dt = new Date(y, m, dayNum);
    return (
      dt.getFullYear() +
      '-' +
      String(dt.getMonth() + 1).padStart(2, '0') +
      '-' +
      String(dt.getDate()).padStart(2, '0')
    );
  }

  // Prefer typed appointment cards; fallback to any .dc-event with a time
  let all = [...document.querySelectorAll('.dc-event.dc-event-type-appt, .dl-event-appointment.dc-event')];
  if (!all.length) {
    all = [...document.querySelectorAll('.dc-event')].filter(el =>
      /appt|appointment/i.test(el.className || '')
    );
  }
  if (!all.length) {
    all = [...document.querySelectorAll('[class*="dl-event-appointment"]')];
  }
  if (!all.length) {
    all = [...document.querySelectorAll('.dc-event')];
  }

  const dayHeaders = [...document.querySelectorAll('.column-header')].filter(h => {
    const t = (h.innerText || '').replace(/\s+/g, ' ').trim();
    return /\b(lun|mar|mer|jeu|ven|sam|dim)\b/i.test(t) && /\d{1,2}/.test(t);
  });
  const colCenters = dayHeaders.map(h => {
    const r = h.getBoundingClientRect();
    const t = (h.innerText || '').replace(/\s+/g, ' ').trim();
    const dm = t.match(/(\d{1,2})/);
    return {
      cx: r.x + r.width / 2,
      x0: r.x,
      x1: r.x + r.width,
      dayNum: dm ? parseInt(dm[1], 10) : null,
      label: t,
    };
  }).filter(c => c.cx > 0 && c.dayNum != null);

  // Si les en-têtes montrent une baisse (30 → 1), forcer cross-month
  if (!crossMonth && colCenters.length >= 2) {
    for (let i = 1; i < colCenters.length; i++) {
      if (colCenters[i].dayNum < colCenters[i - 1].dayNum) {
        crossMonth = true;
        if (startDay == null) startDay = colCenters[0].dayNum;
        break;
      }
    }
  }

  const events = [];
  const seen = new Set();
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (r.width < 20 || r.height < 6 || r.y < 60) continue;
    if (r.width > 500 || r.height > 280) continue;
    const titleEl = el.querySelector('.dc-event-title');
    const t = ((titleEl && titleEl.innerText) || el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 160) continue;
    const tm = t.match(/\b(\d{1,2})\s*[h:]\s*(\d{2})\b/i) || t.match(/^(\d{1,2}):(\d{2})\b/);
    if (!tm) continue;
    const hh = String(tm[1]).padStart(2, '0');
    const mm = tm[2];
    const cx = r.x + r.width / 2;
    let dayNum = foundDays[0] || new Date().getDate();
    if (colCenters.length) {
      let best = colCenters[0];
      let bestDist = Infinity;
      for (const c of colCenters) {
        if (cx >= c.x0 - 2 && cx <= c.x1 + 2) {
          best = c;
          bestDist = 0;
          break;
        }
        const d = Math.abs(cx - c.cx);
        if (d < bestDist) { bestDist = d; best = c; }
      }
      if (best && best.dayNum != null) dayNum = best.dayNum;
    } else if (foundDays.length) {
      const gridLeft = 300;
      const gridWidth = Math.max(700, window.innerWidth - gridLeft - 40);
      const col = Math.min(foundDays.length - 1, Math.max(0, Math.floor((cx - gridLeft) / (gridWidth / foundDays.length))));
      dayNum = foundDays[col] || foundDays[0];
    }
    const iso = dayNumToIso(dayNum);
    let label = t.replace(/\b\d{1,2}\s*[h:]\s*\d{2}\b/ig, '').trim();
    label = label.replace(/\b\d{1,2}:\d{2}\b/g, '').trim();
    label = label.replace(/@+\s*$/g, '').trim();
    if (!label || /^(pause|absence|déjeuner|dejeuner|indisponible)\b/i.test(label)) continue;
    const key = iso + '|' + hh + ':' + mm + '|' + label.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    events.push({
      appointment_date: iso,
      appointment_time: hh + ':' + mm,
      label: label.slice(0, 80),
      x: Math.round(cx),
      y: Math.round(r.y + Math.min(12, Math.max(4, r.height / 2))),
    });
  }
  return {
    events,
    foundDays,
    year,
    month: endMonth + 1,
    startDay,
    endDay,
    crossMonth,
    rawCards: all.length,
  };
}
