/* 日々リズム：暗号化データをブラウザ内で復号して表示する。外部へは何も送信しない。
   暗号形式は pipeline/encrypt.py と対になる。変更するときは両方を同時に直すこと。 */
(() => {
  'use strict';

  const STORE_KEY = 'hibi-rhythm-passphrase';
  const THEME_KEY = 'hibi-rhythm-theme';
  const DOW = ['日', '月', '火', '水', '木', '金', '土'];
  const BLANK = '—';   // 記録していない（判定できなかった）項目。理由は書かない
  const state = { days: [], byDate: new Map(), index: 0, range: 14, end: null };

  const $ = (id) => document.getElementById(id);
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  /* ---------- 表記 ---------- */
  const pad = (n) => String(n).padStart(2, '0');
  const whole = (min) => Math.floor(min + 1e-9);
  function hm(min) {
    const m = whole(min);
    return m >= 60 ? `${Math.floor(m / 60)}時間${m % 60}分` : `${m}分`;
  }
  // 0より大きく1分に満たない時間は、切り捨てて「0分」とせず「1分未満」と書く（日計・一覧・グラフ説明で共通）
  const underMinute = (min) => min > 0 && min < 1;
  const hmShort = (min) => (underMinute(min) ? '1分未満' : hm(min));
  function short(min) {
    const m = whole(min);
    return `${Math.floor(m / 60)}:${pad(m % 60)}`;
  }
  function clock(min) {
    const m = Math.round(min);
    return `${pad(Math.floor(m / 60))}:${pad(m % 60)}`;
  }
  function durNode(min) {
    const frag = document.createDocumentFragment();
    if (underMinute(min)) {
      frag.append('1', el('small', null, '分未満'));
      return frag;
    }
    const m = whole(min);
    if (m >= 60) frag.append(String(Math.floor(m / 60)), el('small', null, '時間'));
    frag.append(String(m % 60), el('small', null, '分'));
    return frag;
  }
  // 日付は日本時間の暦日を表す文字列。見る端末の時差や夏時間に左右されないよう、計算は UTC の暦で行う
  function parseDate(text) {
    const [y, m, d] = text.split('-').map(Number);
    return { y, m, d, dow: DOW[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] };
  }
  function longDate(text) {
    const p = parseDate(text);
    return `${p.y}年${p.m}月${p.d}日（${p.dow}）`;
  }
  function addDays(text, count) {
    const p = parseDate(text);
    const t = new Date(Date.UTC(p.y, p.m - 1, p.d + count));
    return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
  }

  /* ---------- 値の取り出し ----------
     判定できなかった睡眠・PCはデータに含まれない（項目自体がない。両方ない日は日付ごとない）。
     「値があるか」の判定はここだけに置き、表示・棒グラフ・平均のすべてがこれを使う。
     pipeline/merge.py の sleep_range / pc_state と対になる。 */
  const isNum = (value) => typeof value === 'number' && Number.isFinite(value);
  // 睡眠：状態が「確定」「一部不明」で、下限と上限の両方がある日だけ。
  function sleepRange(sleep) {
    if (!sleep || (sleep.state !== 'confirmed' && sleep.state !== 'partial')) return null;
    return isNum(sleep.lower) && isNum(sleep.upper) ? [sleep.lower, sleep.upper] : null;
  }
  // 下限と上限が表記の上で同じなら1つだけ書く（1分未満の差で「7時間0分〜7時間0分」としない）
  function spanText(low, high, format) {
    const a = underMinute(low) ? '1分未満' : format(low);
    const b = underMinute(high) ? '1分未満' : format(high);
    return a === b ? b : `${a}〜${b}`;
  }
  function sleepText(sleep, format) {
    const range = sleepRange(sleep);
    return range ? spanText(range[0], range[1], format) : BLANK;
  }
  // PC：ActivityWatch が記録できた時間だけを持つ。ok は確定、caution は参考値（過大の可能性）。
  const pcKind = (pc) => (pc && isNum(pc.active) && ['ok', 'caution'].includes(pc.state) ? pc.state : null);
  const pcMinutes = (pc) => (pcKind(pc) ? pc.active / 60 : null);
  function pcText(pc, format) {
    const minutes = pcMinutes(pc);
    if (minutes == null) return BLANK;
    return underMinute(minutes) ? '1分未満' : format(minutes);
  }
  const pcMark = (pc) => (pcKind(pc) === 'caution' ? '参考値' : '');
  const segmentsOf = (part) => (part && Array.isArray(part.segments) ? part.segments : []);
  const appName = (name) => name.replace(/\.exe$/i, '');

  /* ---------- タイムライン ---------- */
  function block(a, b, cls, tip) {
    const node = el('span', `blk ${cls}`);
    node.style.left = `${(a / 1440) * 100}%`;
    node.style.width = `${((b - a) / 1440) * 100}%`;
    node.dataset.tip = tip;
    return node;
  }
  function lanes(rec) {
    const wrap = el('span', 'lanes');
    const sleep = el('span', 'lane');
    const pc = el('span', 'lane');
    if (rec) {
      for (const [a, b, kind] of segmentsOf(rec.sleep)) {
        const name = kind === 'u' ? '睡眠（実睡眠は不明）' : '睡眠';
        sleep.append(block(a, b, kind === 'u' ? 'is-soft' : 'is-sleep', `${name}\n${clock(a)}〜${clock(b)}（${hmShort(b - a)}）`));
      }
      // 区間は1分以下の隙間を結合して描いている。時間は区間の長さではなく、実際の稼働分（3番目の値）を出す。
      for (const [a, b, active] of segmentsOf(rec.pc)) {
        const amount = isNum(active) ? `（うち稼働 ${hmShort(active)}）` : '';
        pc.append(block(a, b, 'is-pc', `PC稼働\n${clock(a)}〜${clock(b)}${amount}`));
      }
    }
    wrap.append(sleep, pc);
    return wrap;
  }
  function hoursAxis() {
    const axis = el('span', 'hours');
    [0, 6, 12, 18, 24].forEach((hour) => {
      const label = el('span', hour === 0 ? 'is-first' : hour === 24 ? 'is-last' : null, String(hour));
      label.style.left = `${(hour / 24) * 100}%`;
      axis.append(label);
    });
    return axis;
  }
  /* 24時間の文字盤：0時を上にした時計回り。外周が睡眠、内周がPC。 */
  const SVG_NS = 'http://www.w3.org/2000/svg';
  function svg(tag, attrs, cls) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    if (cls) node.setAttribute('class', cls);
    return node;
  }
  function polar(r, min) {
    const angle = (min / 1440) * Math.PI * 2 - Math.PI / 2;
    return [120 + r * Math.cos(angle), 120 + r * Math.sin(angle)];
  }
  function arc(r, a, b, cls, tip) {
    let node;
    if (b - a >= 1439.5) {
      node = svg('circle', { cx: 120, cy: 120, r }, cls);
    } else {
      const [x1, y1] = polar(r, a);
      const [x2, y2] = polar(r, b);
      const large = b - a > 720 ? 1 : 0;
      node = svg('path', { d: `M${x1.toFixed(2)} ${y1.toFixed(2)}A${r} ${r} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}` }, cls);
    }
    node.dataset.tip = tip;
    return node;
  }
  function dial(rec) {
    const root = svg('svg', { viewBox: '0 0 240 240', role: 'img' }, 'dial');
    const defs = svg('defs');
    const hatch = svg('pattern', { id: 'dial-hatch', width: 5, height: 5, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' });
    hatch.append(svg('rect', { width: 5, height: 5 }, 'hatch-bg'), svg('rect', { width: 1.4, height: 5 }, 'hatch-line'));
    defs.append(hatch);
    root.append(defs);
    root.append(svg('circle', { cx: 120, cy: 120, r: 44 }, 'dial-face'));
    root.append(svg('circle', { cx: 120, cy: 120, r: 86 }, 'dial-track track-sleep'), svg('circle', { cx: 120, cy: 120, r: 60 }, 'dial-track track-pc'));
    root.append(svg('circle', { cx: 120, cy: 120, r: 104 }, 'dial-ticks'));
    for (const hour of [0, 6, 12, 18]) {
      const [x1, y1] = polar(98, hour * 60);
      const [x2, y2] = polar(110, hour * 60);
      root.append(svg('line', { x1, y1, x2, y2 }, 'dial-major'));
      const [tx, ty] = polar(124 - 6, hour * 60);
      const label = svg('text', { x: tx.toFixed(1), y: ty.toFixed(1) }, `dial-hour h${hour}`);
      label.textContent = String(hour);
      root.append(label);
    }
    const spoken = [];
    for (const [a, b, kind] of segmentsOf(rec.sleep)) {
      const name = kind === 'u' ? '睡眠（実睡眠は不明）' : '睡眠';
      root.append(arc(86, a, b, kind === 'u' ? 'arc arc-soft' : 'arc arc-sleep', `${name}
${clock(a)}〜${clock(b)}（${hmShort(b - a)}）`));
      spoken.push(`${name} ${clock(a)}から${clock(b)}`);
    }
    const pcSegments = segmentsOf(rec.pc);
    for (const [a, b, active] of pcSegments) {
      const amount = isNum(active) ? `（うち稼働 ${hmShort(active)}）` : '';
      root.append(arc(60, a, b, 'arc arc-pc', `PC稼働
${clock(a)}〜${clock(b)}${amount}`));
      // ライトテーマでは琥珀の帯と背景の差が小さいため、帯の内外に濃い輪郭を引く
      root.append(arc(67, a, b, 'arc-pc-edge', ''), arc(53, a, b, 'arc-pc-edge', ''));
    }
    if (pcSegments.length) spoken.push(`PC稼働 ${pcSegments.length}区間`);
    root.setAttribute('aria-label', `0時から24時の文字盤。${spoken.join('、') || '記録された区間はありません'}`);
    return root;
  }
  function badge(text, warn) {
    return el('span', warn ? 'badge is-warn' : 'badge', text);
  }

  /* ---------- その日のサマリーと詳細 ---------- */
  function renderDay() {
    const rec = state.days[state.index];
    $('day-title').textContent = longDate(rec.date);
    $('prev').disabled = state.index === 0;
    $('next').disabled = state.index === state.days.length - 1;

    const sleepValue = $('sleep-value');
    const sleepNote = $('sleep-note');
    const range = sleepRange(rec.sleep);
    sleepValue.replaceChildren();
    sleepValue.classList.toggle('is-unknown', !range);
    if (!range) {
      sleepValue.textContent = BLANK;   // 記録しなかった項目は「—」だけ。理由や「記録なし」は書かない
      sleepNote.replaceChildren();
    } else {
      if (!spanText(range[0], range[1], hm).includes('〜')) sleepValue.append(durNode(range[1]));
      else {
        // 幅のある値は「下限〜」と「上限」の間でだけ折り返す（時間と分の間では切らない）
        const low = el('span', 'dur');
        low.append(durNode(range[0]), el('span', 'range-sep', '〜'));
        const high = el('span', 'dur');
        high.append(durNode(range[1]));
        sleepValue.append(low, document.createElement('wbr'), high);
      }
      sleepNote.replaceChildren(el('span', null, '0〜24時に眠っていた時間'));
      if (rec.sleep.state === 'partial') sleepNote.append(badge('一部不明'));
    }

    const pcValue = $('pc-value');
    const pcNote = $('pc-note');
    const minutes = pcMinutes(rec.pc);
    pcValue.replaceChildren();
    pcValue.classList.toggle('is-unknown', minutes == null);
    if (minutes == null) {
      pcValue.textContent = BLANK;
      pcNote.replaceChildren();
    } else {
      pcValue.append(durNode(minutes));
      pcNote.replaceChildren(el('span', null, '操作中と判定された時間'));
      if (rec.pc.state === 'caution') pcNote.append(badge('参考値', true));
    }

    const dialKey = el('p', 'dial-key');
    const outer = el('span');
    outer.append(el('span', 'key key-sleep'), '外側は睡眠');
    const inner = el('span');
    inner.append(el('span', 'key key-pc'), '内側はPC');
    dialKey.append(outer, inner);
    $('day-dial').replaceChildren(dial(rec), dialKey);
    renderDetail(rec);
  }

  function fact(list, term, value) {
    list.append(el('dt', null, term), el('dd', null, value));
  }

  function renderDetail(rec) {
    const box = $('detail');
    box.replaceChildren();

    const sleepBox = el('div');
    sleepBox.append(el('h3', null, '睡眠の内訳（この日に目覚めた分）'));
    const sleep = rec.sleep || {};
    const facts = el('dl', 'facts');
    if (sleep.bed && sleep.wake) fact(facts, '就寝 → 起床', `${sleep.bed} → ${sleep.wake}`);
    if (sleep.night != null) fact(facts, '眠っていた時間', hmShort(sleep.night));
    if (rec.steps != null) fact(facts, '歩数', `${rec.steps.toLocaleString('ja-JP')}歩`);
    if (facts.children.length) sleepBox.append(facts);
    else sleepBox.append(el('p', 'empty', sleepRange(rec.sleep) ? '内訳の記録がありません' : BLANK));
    const stages = [['深い睡眠', 'stage-deep', sleep.deep], ['レム睡眠', 'stage-rem', sleep.rem], ['浅い睡眠', 'stage-light', sleep.light]]
      .filter((stage) => stage[2] != null && stage[2] > 0);
    if (stages.length) {
      const bar = el('div', 'stages');
      const legend = el('ul', 'legend');
      for (const [name, cls, value] of stages) {
        const part = el('span', cls);
        part.style.flex = `${value} 1 0`;
        part.dataset.tip = `${name}\n${hmShort(value)}`;
        bar.append(part);
        const item = el('li');
        item.append(el('span', `key ${cls}`), `${name} ${hmShort(value)}`);
        legend.append(item);
      }
      bar.setAttribute('role', 'img');
      bar.setAttribute('aria-label', stages.map((stage) => `${stage[0]} ${hmShort(stage[2])}`).join('、'));
      sleepBox.append(bar, legend);
    }

    const pcBox = el('div');
    pcBox.append(el('h3', null, 'PCで使ったアプリ'));
    const pc = rec.pc;
    if (pcKind(pc) && pc.apps && pc.apps.length && pc.active > 0) {
      // 上位のアプリは1分未満でも1件ずつ表示する。「ほか」は上位に入らなかった分だけ。
      const list = el('div', 'apps');
      for (const app of pc.apps) {
        const row = el('div', 'app');
        const bar = el('div', 'app-bar');
        const fill = el('span');
        fill.style.width = `${Math.max((app.seconds / pc.active) * 100, 0.5)}%`;
        bar.append(fill);
        const time = hmShort(app.seconds / 60);
        row.append(el('span', 'app-name', appName(app.name)), el('span', 'app-time', time), bar);
        list.append(row);
      }
      pcBox.append(list);
      const rest = pc.apps_other || { count: 0, seconds: 0 };
      if (rest.count) pcBox.append(el('p', 'empty', `ほか${rest.count}件（合計 ${hmShort(rest.seconds / 60)}）`));
    } else {
      pcBox.append(el('p', 'empty', pcKind(pc) ? 'アプリの記録がありません' : BLANK));
    }
    // 文字盤のPC区間は読み上げでは区間数しか伝わらないため、開始・終了・稼働時間をキーボードで開ける一覧にも出す
    const pcSegments = pcKind(pc) ? segmentsOf(pc) : [];
    if (pcSegments.length) {
      const spans = el('details', 'spans');
      spans.append(el('summary', null, `PC稼働の区間（${pcSegments.length}区間）`));
      const list = el('ul');
      for (const [a, b, active] of pcSegments) {
        const amount = isNum(active) ? `　稼働 ${hmShort(active)}` : '';
        list.append(el('li', null, `${clock(a)}〜${clock(b)}${amount}`));
      }
      spans.append(list);
      pcBox.append(spans);
    }
    box.append(sleepBox, pcBox);

    const caveat = el('div', 'caveat');
    if (pcKind(pc) === 'caution') {
      caveat.append(el('p', null, `PC：操作中の判定が${hm(pc.longest_not_afk / 60)}途切れずに続いた区間があります。機器の影響で席を離れていた時間も含まれている可能性があるため、参考値としています。`));
    }
    for (const warning of rec.warnings || []) caveat.append(el('p', null, `確認中：${warning}`));
    if (sleep.note) {
      const memo = el('details');
      memo.append(el('summary', null, '睡眠集計のメモ'), el('p', null, sleep.note));
      caveat.append(memo);
    }
    if (caveat.children.length) box.append(caveat);
  }

  /* ---------- リズム表 ---------- */
  // 期間の終点はビルド対象の最終日（データの end ＝ ビルドした日の前日）。直近に記録のない日が続いても
  // 終点を前へずらさず、その日は「—」と表示する。end を持たない古いデータだけ、最後の記録の日を使う。
  function latestDate() {
    return state.end || state.days[state.days.length - 1].date;
  }
  function renderRhythm() {
    const box = $('rhythm');
    box.replaceChildren();
    const head = el('div', 'rhythm-head');
    head.append(el('span'), hoursAxis(), el('span'));
    box.append(head);
    const selected = state.days[state.index].date;
    for (let i = 0; i < state.range; i += 1) {
      const date = addDays(latestDate(), -i);
      const rec = state.byDate.get(date);
      const p = parseDate(date);
      const row = el('button', 'row');
      row.type = 'button';
      const label = el('span', 'row-date', `${p.m}/${p.d}`);
      label.append(el('small', null, p.dow));
      const totals = el('span', 'row-totals');
      const sleepLine = el('span');
      const pcLine = el('span');
      sleepLine.append(el('b', null, '睡'), rec ? sleepText(rec.sleep, short) : '—');
      pcLine.append(el('b', null, 'PC'), rec ? pcText(rec.pc, short) + (pcKind(rec.pc) === 'caution' ? ' ※' : '') : '—');
      totals.append(sleepLine, pcLine);
      if (rec) {
        row.dataset.date = date;
        // 画面の「※」（参考値）も読み上げに含める
        const mark = pcMark(rec.pc);
        row.setAttribute('aria-label', `${longDate(date)} 睡眠 ${sleepText(rec.sleep, hm)}、PC ${pcText(rec.pc, hm)}${mark ? `（${mark}）` : ''}`);
        if (date === selected) {
          row.classList.add('is-selected');
          row.setAttribute('aria-current', 'date');
        }
      } else {
        row.disabled = true;
      }
      row.append(label, lanes(rec), totals);
      box.append(row);
    }
  }

  /* ---------- 推移 ---------- */
  function average(values) {
    return values.reduce((sum, value) => sum + value, 0) / values.length;
  }
  // avg は記録のある日の平均 [下限, 上限]（分）。記録のある日がなければ null で、線を引かない
  function chart(title, keyClass, avgText, top, dates, tips, bars, avg, avgClass) {
    const wrap = el('div', 'chart');
    const head = el('div', 'chart-head');
    head.append(el('span', `key ${keyClass}`), el('span', null, title), el('span', 'avg', avgText));
    const plot = el('div', 'plot');
    for (let minutes = 0; minutes <= top; minutes += 360) {
      const tick = el('div', minutes === 0 ? 'tick is-base' : 'tick');
      tick.style.bottom = `${(minutes / top) * 100}%`;
      tick.append(el('span', null, `${minutes / 60}時間`));
      plot.append(tick);
    }
    if (avg) {
      const line = el('div', `avg-line ${avgClass}`);
      line.style.bottom = `${(avg[0] / top) * 100}%`;
      line.style.height = `${((avg[1] - avg[0]) / top) * 100}%`;
      line.setAttribute('aria-hidden', 'true');
      plot.append(line);
    }
    const cols = el('div', 'cols');
    const labels = el('div', 'xlabels');
    const step = dates.length <= 14 ? 2 : 5;
    const selected = state.days[state.index].date;
    dates.forEach((date, i) => {
      const col = el('button', 'col');
      col.type = 'button';
      col.dataset.tip = tips[i];
      col.setAttribute('aria-label', tips[i].replace('\n', ' '));
      if (state.byDate.has(date)) col.dataset.date = date;
      else col.disabled = true;
      if (date === selected) col.classList.add('is-selected');
      col.append(bars[i] || el('span', 'none-mark'));
      cols.append(col);
      const p = parseDate(date);
      labels.append(el('span', null, (dates.length - 1 - i) % step === 0 ? `${p.m}/${p.d}` : ''));
    });
    plot.append(cols);
    wrap.append(head, plot, labels);
    return wrap;
  }
  function renderTrend() {
    const box = $('trend');
    const dates = [];
    for (let i = state.range - 1; i >= 0; i -= 1) dates.push(addDays(latestDate(), -i));
    const recs = dates.map((date) => state.byDate.get(date) || null);
    const sleeps = recs.map((rec) => (rec ? sleepRange(rec.sleep) : null));
    const pcs = recs.map((rec) => (rec ? pcMinutes(rec.pc) : null));
    const peak = Math.max(720, ...sleeps.filter(Boolean).map((range) => range[1]), ...pcs.filter((value) => value != null));
    const top = Math.ceil(peak / 360) * 360;
    const dayLabel = (date) => {
      const p = parseDate(date);
      return `${p.m}/${p.d}（${p.dow}）`;
    };

    const knownSleep = sleeps.filter(Boolean);
    let sleepAvg = '記録のある日がありません';
    let sleepMean = null;
    if (knownSleep.length) {
      const low = average(knownSleep.map((range) => range[0]));
      const high = average(knownSleep.map((range) => range[1]));
      sleepMean = [low, high];
      sleepAvg = `平均 ${spanText(low, high, hm)}（記録のある${knownSleep.length}日）`;
    }
    const sleepBars = sleeps.map((range) => {
      if (!range) return null;
      const bar = el('span', 'bar');
      bar.style.height = `${(range[1] / top) * 100}%`;
      if (range[1] > range[0]) {
        const soft = el('span', 'bar-soft');
        soft.style.height = `${((range[1] - range[0]) / range[1]) * 100}%`;
        bar.append(soft);
      }
      bar.append(el('span', 'bar-solid'));
      return bar;
    });
    const sleepTips = dates.map((date, i) => `${dayLabel(date)}\n睡眠 ${recs[i] ? sleepText(recs[i].sleep, hm) : BLANK}`);

    const knownPc = pcs.filter((value) => value != null);
    const pcAvg = knownPc.length ? `平均 ${hmShort(average(knownPc))}（記録のある${knownPc.length}日）` : '記録のある日がありません';
    const pcBars = pcs.map((value) => {
      if (value == null) return null;
      const bar = el('span', 'bar bar-pc');
      bar.style.height = `${(value / top) * 100}%`;
      return bar;
    });
    const pcTips = dates.map((date, i) => {
      const rec = recs[i];
      const mark = rec ? pcMark(rec.pc) : '';
      return `${dayLabel(date)}\nPC ${rec ? pcText(rec.pc, hm) : BLANK}${mark ? `（${mark}）` : ''}`;
    });

    const pcMean = knownPc.length ? [average(knownPc), average(knownPc)] : null;
    box.replaceChildren(
      chart('睡眠（0〜24時）', 'key-sleep', sleepAvg, top, dates, sleepTips, sleepBars, sleepMean, 'avg-sleep'),
      chart('PC（操作中と判定された時間）', 'key-pc', pcAvg, top, dates, pcTips, pcBars, pcMean, 'avg-pc'),
    );
  }

  /* ---------- 表 ---------- */
  function renderTable() {
    const table = el('table');
    const head = el('tr');
    ['日付', '睡眠（0〜24時）', '就寝', '起床', 'PC', '歩数', '備考'].forEach((name) => head.append(el('th', null, name)));
    const thead = el('thead');
    thead.append(head);
    const body = el('tbody');
    for (const rec of [...state.days].reverse()) {
      const p = parseDate(rec.date);
      const notes = [];
      if (sleepRange(rec.sleep) && rec.sleep.state === 'partial') notes.push('睡眠は一部不明');
      if (pcMark(rec.pc)) notes.push(`PCは${pcMark(rec.pc)}`);
      const sleep = sleepRange(rec.sleep) ? rec.sleep : {};
      const row = el('tr');
      [`${p.y}/${pad(p.m)}/${pad(p.d)}（${p.dow}）`, sleepText(rec.sleep, hm), sleep.bed || BLANK, sleep.wake || BLANK,
        pcText(rec.pc, hm), rec.steps == null ? BLANK : rec.steps.toLocaleString('ja-JP'), notes.join('、')]
        .forEach((value) => row.append(el('td', null, value)));
      body.append(row);
    }
    table.append(thead, body);
    $('table').replaceChildren(table);
  }

  function renderPeriod() {
    renderRhythm();
    renderTrend();
    document.querySelectorAll('.seg button[data-range]').forEach((button) => {
      button.setAttribute('aria-pressed', String(Number(button.dataset.range) === state.range));
    });
  }
  // リズム表・推移で日を選んでも画面は動かさず（比較中の位置を保つ）、選んだ行のそばに詳細への近道を出す
  function showJump(target) {
    document.querySelectorAll('.jump').forEach((node) => node.remove());
    const anchor = target && (target.classList.contains('row') ? target : target.closest('.chart'));
    if (!anchor) return;
    const jump = el('button', 'jump', 'この日の詳細を見る ↑');
    jump.type = 'button';
    jump.addEventListener('click', () => {
      jump.remove();
      const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      document.querySelector('.day').scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
      $('day-title').focus({ preventScroll: true });
    });
    anchor.after(jump);
  }
  function select(date) {
    const index = state.days.findIndex((rec) => rec.date === date);
    showJump(null);
    if (index < 0 || index === state.index) return;
    state.index = index;
    renderDay();
    document.querySelectorAll('#rhythm [data-date], #trend [data-date]').forEach((node) => {
      const selected = node.dataset.date === date;
      node.classList.toggle('is-selected', selected);
      if (node.classList.contains('row')) {
        if (selected) node.setAttribute('aria-current', 'date');
        else node.removeAttribute('aria-current');
      }
    });
  }

  /* ---------- 復号 ----------
     失敗の理由を3つに分け、利用者に「合言葉が違う」と出すのは AES-GCM の認証に失敗したときだけにする。
     ・DataError：データの形式が想定と違う（封筒の項目・値・長さ、復号後の中身）
     ・WrongPassphrase：合言葉が違う（データが壊れている場合も区別できない）
     ・それ以外：表示の処理の不具合など */
  class DataError extends Error {}
  class WrongPassphrase extends Error {}
  // 封筒の決まった値。pipeline/encrypt.py の check_envelope と同じ（合成データかどうかは問わない）。
  // 回数も固定値と照らすので、書き換えられたデータで極端な回数の計算をさせられることはない。
  const ENVELOPE = { v: 1, kdf: 'PBKDF2-SHA256', iterations: 600000, cipher: 'AES-256-GCM', compression: 'gzip', aad: 'hibi-rhythm-v1' };
  const SCHEMA = 2;   // pipeline/config.py の SCHEMA_VERSION と同じ
  const BASE64 = /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/;
  function bytes(base64, name) {
    if (typeof base64 !== 'string' || !BASE64.test(base64)) throw new DataError(`${name} を読めません`);
    return Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  }
  function checkEnvelope(envelope) {
    if (!envelope || typeof envelope !== 'object' || Array.isArray(envelope)) throw new DataError('暗号化データではありません');
    const keys = Object.keys(envelope).sort().join();
    if (keys !== [...Object.keys(ENVELOPE), 'salt', 'iv', 'data', 'sample'].sort().join()) throw new DataError('項目が想定と違います');
    for (const [key, value] of Object.entries(ENVELOPE)) {
      if (envelope[key] !== value) throw new DataError(`${key} が想定と違います`);
    }
    if (typeof envelope.sample !== 'boolean') throw new DataError('sample が想定と違います');
    const sealed = { salt: bytes(envelope.salt, 'salt'), iv: bytes(envelope.iv, 'iv'), data: bytes(envelope.data, 'data') };
    if (sealed.salt.length !== 16 || sealed.iv.length !== 12 || sealed.data.length <= 16) throw new DataError('長さが想定と違います');
    return sealed;
  }
  // 復号した中身が、この画面の読める形（スキーマ2、日付つきのレコードの配列）であることを確かめる
  function checkDataset(dataset) {
    const isDate = (text) => typeof text === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(text);
    if (!dataset || typeof dataset !== 'object' || dataset.schema !== SCHEMA || !Array.isArray(dataset.days)
        || !dataset.days.every((rec) => rec && typeof rec === 'object' && isDate(rec.date))) {
      throw new DataError('記録の形式が想定と違います');
    }
    return dataset;
  }
  // 合言葉の前後から取り除く文字。trim() は Python の strip() と対象が少し違うため使わず、
  // pipeline/encrypt.py の EDGE_CHARS と同じ文字を明示する。
  const EDGE = '\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff';
  const EDGES = new RegExp(`^[${EDGE}]+|[${EDGE}]+$`, 'g');
  const normalize = (passphrase) => passphrase.normalize('NFKC').replace(EDGES, '');
  // sealed は checkEnvelope が確かめた値。形式は ENVELOPE の固定値だけを使う
  async function decrypt(sealed, passphrase) {
    const encoder = new TextEncoder();
    const material = await crypto.subtle.importKey('raw', encoder.encode(normalize(passphrase)), 'PBKDF2', false, ['deriveKey']);
    const key = await crypto.subtle.deriveKey(
      { name: 'PBKDF2', salt: sealed.salt, iterations: ENVELOPE.iterations, hash: 'SHA-256' },
      material, { name: 'AES-GCM', length: 256 }, false, ['decrypt'],
    );
    let plain;
    try {
      plain = await crypto.subtle.decrypt(
        { name: 'AES-GCM', iv: sealed.iv, additionalData: encoder.encode(ENVELOPE.aad) }, key, sealed.data,
      );
    } catch (error) {
      throw new WrongPassphrase('合言葉が違います');
    }
    let dataset;
    try {
      const stream = new Blob([plain]).stream().pipeThrough(new DecompressionStream('gzip'));
      dataset = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(await new Response(stream).arrayBuffer()));
    } catch (error) {
      throw new DataError('復号したデータを読めません');
    }
    return checkDataset(dataset);
  }
  // 合言葉を保存するのは「この端末に記憶する」を選んだときだけ（localStorage）。
  // 選ばなかった場合はどこにも保存しない。復号した記録はこのページのメモリにあるので表示は続けられ、
  // 再読み込みやタブを閉じたあとは入力し直しになる。
  const store = {
    get() {
      try { return localStorage.getItem(STORE_KEY); } catch (error) { return null; }
    },
    set(value, keep) {
      try {
        if (keep) localStorage.setItem(STORE_KEY, value);
        else localStorage.removeItem(STORE_KEY);
      } catch (error) { /* 保存できない環境でも表示は続ける */ }
    },
    clear() {
      try { localStorage.removeItem(STORE_KEY); } catch (error) { /* 同上 */ }
    },
    dropLegacy() {   // 以前の版がタブ単位で保存していた合言葉を消す
      try { sessionStorage.removeItem(STORE_KEY); } catch (error) { /* 同上 */ }
    },
  };

  function fatal(message) {
    $('fatal-text').textContent = message;
    $('fatal').hidden = false;
    $('gate').hidden = true;
    $('app').hidden = true;
  }
  function open(dataset) {
    state.days = [...dataset.days].sort((a, b) => a.date.localeCompare(b.date));
    if (!state.days.length) {
      fatal('まだ記録がありません。');
      return;
    }
    state.byDate = new Map(state.days.map((rec) => [rec.date, rec]));
    state.index = state.days.length - 1;
    $('day-title').tabIndex = -1;   // 「この日の詳細を見る」から移動したときの読み上げ位置
    const stamp = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(dataset.generated_at || '');
    const last = state.days[state.days.length - 1].date;
    const end = /^\d{4}-\d{2}-\d{2}$/.test(dataset.end || '') ? dataset.end : null;
    state.end = end && end > last ? end : last;
    $('updated').textContent = stamp ? `最終更新 ${stamp[1]}/${stamp[2]}/${stamp[3]} ${stamp[4]}:${stamp[5]}` : '';
    $('sample-banner').hidden = !dataset.sample;
    $('gate').hidden = true;
    $('app').hidden = false;
    renderDay();
    renderPeriod();
    renderTable();
  }

  // 合言葉の誤り以外の失敗。合言葉は正しいかもしれないので、記憶した合言葉は消さない
  function failed(error) {
    console.error(error);
    if (error instanceof DataError) {
      fatal('データの形式が想定と違うため表示できません。時間をおいて再読み込みしても直らない場合は、共有した人に知らせてください。');
    } else {
      fatal('表示の途中で問題が起きました。再読み込みしても直らない場合は、共有した人に知らせてください。');
    }
  }
  function show(dataset) {
    try {
      open(dataset);
    } catch (error) {
      failed(error);
    }
  }

  async function boot() {
    if (!window.crypto || !crypto.subtle || typeof DecompressionStream === 'undefined') {
      fatal('このブラウザでは表示できません。ブラウザを最新版に更新してから開き直してください。');
      return;
    }
    let text;
    try {
      const response = await fetch('data.enc.json', { cache: 'no-store' });
      if (!response.ok) throw new Error(String(response.status));
      text = await response.text();
    } catch (error) {
      fatal('データを読み込めませんでした。時間をおいて再読み込みしてください。');
      return;
    }
    let sealed;
    try {
      let envelope;
      try {
        envelope = JSON.parse(text);
      } catch (error) {
        throw new DataError('暗号化データを読めません');
      }
      sealed = checkEnvelope(envelope);   // 合言葉を聞く前に、形式の誤りを見つける
    } catch (error) {
      failed(error);
      return;
    }
    store.dropLegacy();
    const saved = store.get();
    if (saved) {
      let dataset = null;
      try {
        dataset = await decrypt(sealed, saved);
      } catch (error) {
        if (!(error instanceof WrongPassphrase)) {
          failed(error);
          return;
        }
        store.clear();   // 合言葉が変わった。入力し直してもらう
      }
      if (dataset) {
        show(dataset);
        return;
      }
    }
    $('gate').hidden = false;
    $('pass').focus();
    $('show-pass').addEventListener('change', (event) => {
      $('pass').type = event.target.checked ? 'text' : 'password';
    });
    $('gate-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const button = $('gate-submit');
      const message = $('gate-error');
      const passphrase = $('pass').value;
      button.disabled = true;
      button.textContent = '確認中…';
      message.hidden = true;
      let dataset;
      try {
        dataset = await decrypt(sealed, passphrase);
      } catch (error) {
        if (error instanceof WrongPassphrase) {
          message.textContent = '合言葉が違うようです。もう一度確認してください。';
          message.hidden = false;
          $('pass').select();
        } else {
          failed(error);
        }
        return;
      } finally {
        button.disabled = false;
        button.textContent = '開く';
      }
      store.set(passphrase, $('remember').checked);
      $('pass').value = '';
      show(dataset);
    });
  }

  /* ---------- 画面の明るさ ----------
     ライト／ダークの選択だけを localStorage に残す（合言葉とは別）。未選択なら端末の設定に従う。 */
  const darkQuery = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function savedTheme() {
    try {
      const value = localStorage.getItem(THEME_KEY);
      return value === 'light' || value === 'dark' ? value : null;
    } catch (error) { return null; }
  }
  function applyTheme(choice) {
    if (choice) document.documentElement.dataset.theme = choice;
    else delete document.documentElement.dataset.theme;
    const current = choice || (darkQuery && darkQuery.matches ? 'dark' : 'light');
    document.querySelectorAll('[data-theme-choice]').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.themeChoice === current));
    });
  }
  applyTheme(savedTheme());
  document.querySelectorAll('[data-theme-choice]').forEach((button) => {
    button.addEventListener('click', () => {
      const choice = button.dataset.themeChoice;
      try { localStorage.setItem(THEME_KEY, choice); } catch (error) { /* 保存できなくても今の表示は切り替える */ }
      applyTheme(choice);
    });
  });
  if (darkQuery && darkQuery.addEventListener) {
    darkQuery.addEventListener('change', () => applyTheme(savedTheme()));
  }

  /* ---------- 操作 ---------- */
  $('prev').addEventListener('click', () => select(state.days[Math.max(state.index - 1, 0)].date));
  $('next').addEventListener('click', () => select(state.days[Math.min(state.index + 1, state.days.length - 1)].date));
  $('lock').addEventListener('click', () => {
    store.clear();
    location.reload();
  });
  document.querySelectorAll('.seg button[data-range]').forEach((button) => {
    button.addEventListener('click', () => {
      const range = Number(button.dataset.range);
      if (range === state.range) return;
      state.range = range;
      renderPeriod();
    });
  });
  for (const id of ['rhythm', 'trend']) {
    $(id).addEventListener('click', (event) => {
      const target = event.target.closest('[data-date]');
      if (!target) return;
      select(target.dataset.date);
      showJump(target);
    });
  }
  window.addEventListener('beforeprint', () => {
    $('table-details').open = true;
  });

  const tip = $('tip');
  function placeTip(event) {
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    let x = event.clientX + 12;
    let y = event.clientY + 16;
    if (x + width > window.innerWidth - 8) x = Math.max(window.innerWidth - width - 8, 8);
    if (y + height > window.innerHeight - 8) y = event.clientY - height - 12;
    tip.style.left = `${x}px`;
    tip.style.top = `${y}px`;
  }
  document.addEventListener('pointerover', (event) => {
    const target = event.target.closest ? event.target.closest('[data-tip]') : null;
    if (!target) {
      tip.hidden = true;
      return;
    }
    tip.textContent = target.dataset.tip;
    tip.hidden = false;
    placeTip(event);
  });
  document.addEventListener('pointermove', (event) => {
    if (!tip.hidden) placeTip(event);
  });
  document.addEventListener('scroll', () => { tip.hidden = true; }, { passive: true });

  boot();
})();
