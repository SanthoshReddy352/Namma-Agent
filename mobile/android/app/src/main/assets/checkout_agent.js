// Phase 23.4 on the phone: the in-page helper for guarded card checkout.
// Injected at document start into the merchant's page and the payment providers'
// frames only (WebViewCompat origin rules). It never decides anything: the app's
// code sends one command at a time ({id, cmd, args}) and gets one answer back.
// The same file is driven from Playwright on the desktop for a rehearsal.
(function () {
  if (window.__nammaPay) return;
  var FID = Math.random().toString(36).slice(2, 10);
  var LAST = null;
  var bridge = window.nammaPay || null;

  var PARTS = {
    number: ['[autocomplete="cc-number"]', 'input[name="card.number"]', 'input[name*="cardnumber" i]', 'input[name*="card_number" i]',
             'input[id*="cardnumber" i]', 'input[id*="card-number" i]', 'input[name="number"]'],
    expiry: ['[autocomplete="cc-exp"]', 'input[name="card.expiry"]', 'input[name*="expiry" i]', 'input[id*="expiry" i]', 'input[name*="exp-date" i]'],
    exp_month: ['[autocomplete="cc-exp-month"]', 'select[name*="month" i]', 'input[name*="exp_month" i]'],
    exp_year: ['[autocomplete="cc-exp-year"]', 'select[name*="year" i]', 'input[name*="exp_year" i]'],
    name: ['[autocomplete="cc-name"]', 'input[name="card.name"]', 'input[name*="cardname" i]', 'input[name*="card_name" i]', 'input[name*="nameoncard" i]'],
    cvc: ['[autocomplete="cc-csc"]', 'input[name="card.cvv"]', 'input[name*="cvc" i]', 'input[name*="cvv" i]', 'input[id*="cvc" i]',
          'input[id*="cvv" i]', 'input[name*="security" i]']
  };
  var OTP = ['[autocomplete="one-time-code"]', 'input[name*="otp" i]', 'input[id*="otp" i]', 'input[placeholder*="OTP" i]'];
  var CARD_OPTION = /^\s*(cards?|pay by card|(credit|debit)\s*(\/|or|&|and)?\s*(credit|debit)?\s*cards?)\s*$/i;
  var NO_SAVE = /^\s*(maybe later|pay without saving|not now|skip|no,? thanks|don'?t save)/i;
  var PAY_MAIN = /^(pay|place order|complete (order|purchase)|confirm (and|&) pay|pay now)/i;
  var PAY_PROVIDER = /^(pay\b|pay now|continue$|proceed( to pay)?$|make payment)/i;
  var OTP_SUBMIT = /^(submit|verify|confirm|continue|pay)\b/i;
  var OTP_NOT = /(bank'?s page|resend|cancel|change)/i;
  var ORDER_OK = /(thank you|order (is )?(placed|confirmed)|payment (was )?(successful|received|complete))/i;
  var FAILED = /(payment (has )?failed|transaction (has )?failed|payment declined|could not be verified)/i;

  function visible(el) {
    if (!el || !el.isConnected) return false;
    for (var e = el; e && e.nodeType === 1; e = e.parentElement) {
      var st = getComputedStyle(e);
      if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    }
    var r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  }
  function first(sels) {
    for (var i = 0; i < sels.length; i++) {
      var all = document.querySelectorAll(sels[i]);
      for (var j = 0; j < all.length; j++) if (visible(all[j])) return all[j];
    }
    return null;
  }
  function bodyText() { return document.body ? document.body.innerText || '' : ''; }
  function label(el) { return ((el.getAttribute('aria-label') || el.innerText || el.value || '') + '').replace(/\s+/g, ' ').trim(); }
  function buttons(rx) {
    var out = [], all = document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]');
    for (var i = 0; i < all.length; i++) if (visible(all[i]) && !all[i].disabled && rx.test(label(all[i]))) out.push(all[i]);
    return out;
  }
  function tap(el) {
    try { el.scrollIntoView({block: 'center'}); } catch (e) {}
    el.click();
    return true;
  }
  function setValue(el, v) {
    el.focus();
    if (el.tagName === 'SELECT') {
      for (var i = 0; i < el.options.length; i++) {
        var o = el.options[i];
        if (o.value === v || o.text.trim() === v || (v.length === 2 && (o.value.slice(-2) === v || o.text.trim().slice(-2) === v))) {
          el.selectedIndex = i; el.dispatchEvent(new Event('change', {bubbles: true})); return true;
        }
      }
      return false;
    }
    try { el.select(); } catch (e) {}
    var ok = false;
    try { ok = document.execCommand('insertText', false, v); } catch (e) {}
    var digits = function (s) { return String(s || '').replace(/\D/g, ''); };
    var same = digits(v) ? digits(el.value) === digits(v) : el.value === v;
    LAST = {exec: ok, same: same, active: document.activeElement === el, focus: document.hasFocus()};
    if (!ok || !same) {
      var proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
      el.dispatchEvent(new Event('input', {bubbles: true}));
    }
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }
  function captcha() {
    var fs = document.querySelectorAll('iframe');
    for (var i = 0; i < fs.length; i++) {
      var f = fs[i];
      if (!/(hcaptcha|recaptcha|turnstile|captcha)/i.test(f.src || '')) continue;
      if (!visible(f)) continue;
      var r = f.getBoundingClientRect();
      var on = r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
      if (on && r.width >= 150 && r.height >= 150) return true;
    }
    return false;
  }
  // Card method options ("Cards", "Pay by card"): the deepest visible element whose text is just that.
  function cardOptions() {
    var out = [], all = document.body ? document.body.querySelectorAll('*') : [];
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (el.children.length > 6) continue;
      var t = (el.innerText || '').trim();
      if (!t || t.length > 40 || !CARD_OPTION.test(t) || !visible(el)) continue;
      var deeper = false;
      for (var j = 0; j < el.children.length; j++) if (CARD_OPTION.test((el.children[j].innerText || '').trim())) deeper = true;
      if (!deeper) out.push(el);
    }
    return out;
  }

  var CMDS = {
    // The payable total, read from the merchant's page (top frame only, enforced by the app).
    total: function () {
      var rx = /(order total|total payable|amount payable|amount to pay|grand total|you pay|pay now|total)\s*[:\-]?\s*(₹|rs\.?|inr|\$|usd|€|eur|£|gbp)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)/ig;
      var marked = document.querySelector('[data-total],[data-amount-payable],[itemprop=totalPrice]');
      if (marked) {
        var raw = marked.getAttribute('data-total') || marked.getAttribute('data-amount-payable') || marked.getAttribute('content') || marked.innerText;
        var n = parseFloat(String(raw).replace(/[^0-9.]/g, ''));
        if (!isNaN(n)) return {amount: n, currency: marked.getAttribute('data-currency') || ''};
      }
      var text = bodyText(), m, last = null;
      while ((m = rx.exec(text)) !== null) last = m;
      if (!last) return {amount: null, currency: ''};
      var sym = last[2].toLowerCase().replace('.', '');
      var cur = {'₹': 'INR', 'rs': 'INR', 'inr': 'INR', '$': 'USD', 'usd': 'USD', '€': 'EUR', 'eur': 'EUR', '£': 'GBP', 'gbp': 'GBP'}[sym] || '';
      return {amount: parseFloat(last[3].replace(/,/g, '')), currency: cur};
    },
    text: function () { return bodyText().slice(0, 8000); },
    diag: function () { return LAST; },
    state: function () {
      var num = first(PARTS.number), text = bodyText();
      return {number: !!num, filled: !!(num && String(num.value || '').trim()), otp: !!first(OTP), captcha: captcha(),
              ok: ORDER_OK.test(text), failed: FAILED.test(text), options: cardOptions().length, url: location.href};
    },
    // Click the best card option not tried yet; returns its key or null.
    pickCard: function (a) {
      var tried = a.tried || [], opts = cardOptions(), best = null, bestRank = 9;
      for (var i = 0; i < opts.length; i++) {
        var t = opts[i].innerText.trim().toLowerCase(), key = t + '#' + i;
        if (tried.indexOf(key) >= 0) continue;
        var rank = (t === 'cards' || t === 'card') ? 0 : 1;
        if (rank < bestRank) { best = {el: opts[i], key: key}; bestRank = rank; }
      }
      if (!best) return null;
      tap(best.el);
      return best.key;
    },
    fill: function (a) {
      var el = first(PARTS[a.part] || []);
      return el ? setValue(el, String(a.value)) : false;
    },
    unsave: function () {
      var n = 0, all = document.querySelectorAll('input[type=checkbox]');
      for (var i = 0; i < all.length; i++) {
        var el = all[i];
        var lab = ((el.labels && el.labels[0] ? el.labels[0].innerText : '') + ' ' + (el.name || '') + ' ' + (el.id || '')).toLowerCase();
        if (/(save|remember|store).{0,20}card|card.{0,20}(save|future)/.test(lab) && el.checked) { el.click(); n++; }
      }
      return n;
    },
    pay: function (a) {
      var b = buttons(a.main ? PAY_MAIN : PAY_PROVIDER);
      return b.length ? tap(b[0]) : false;
    },
    noSave: function () {
      var named = document.querySelector('button[name="pay_without_saving_card"]');
      if (named && visible(named)) return tap(named);
      var b = buttons(NO_SAVE);
      return b.length ? tap(b[0]) : false;
    },
    fillOtp: function (a) {
      var el = first(OTP);
      return el ? setValue(el, String(a.code)) : false;
    },
    // Separate from fillOtp: the page needs a moment to take the typed code in.
    otpSubmit: function () {
      var el = first(OTP);
      if (!el) return false;
      // The submit nearest the OTP box: a card form's own "Continue" may still be on the page.
      var all = buttons(OTP_SUBMIT).filter(function (x) { return !OTP_NOT.test(label(x)); });
      for (var p = el.parentElement; p; p = p.parentElement) {
        var near = all.filter(function (x) { return p.contains(x); });
        if (near.length) { tap(near[0]); return label(near[0]) || true; }
      }
      return false;
    },
    order: function () {
      var text = bodyText();
      var id = text.match(/(order|booking|transaction|reference)\s*(id|no\.?|number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9_-]{4,})/i);
      var cancel = '', links = document.querySelectorAll('a[href]');
      for (var i = 0; i < links.length; i++) if (/(cancel|refund|return)/i.test(links[i].innerText || '')) { cancel = links[i].href; break; }
      return {order_id: id ? id[3] : '', success: ORDER_OK.test(text), failed: FAILED.test(text), cancel_url: cancel, receipt: text.slice(0, 500)};
    }
  };

  function run(cmd, args) {
    var f = CMDS[cmd];
    if (!f) throw new Error('unknown command ' + cmd);
    return f(args || {});
  }
  window.__nammaPay = {run: run, fid: FID};

  function hook() {
    bridge = bridge || window.nammaPay || null;
    if (!bridge || bridge.__hooked) return;
    bridge.__hooked = true;
    bridge.onmessage = function (e) {
      var m; try { m = JSON.parse(e.data); } catch (x) { return; }
      var out;
      try { out = {t: 'r', id: m.id, fid: FID, ok: true, v: run(m.cmd, m.args)}; }
      catch (err) { out = {t: 'r', id: m.id, fid: FID, ok: false, e: String(err && err.message || err)}; }
      bridge.postMessage(JSON.stringify(out));
    };
    hello();
  }
  function hello() { if (bridge) bridge.postMessage(JSON.stringify({t: 'hi', fid: FID, url: location.href})); }
  hook();
  document.addEventListener('DOMContentLoaded', function () { hook(); hello(); });
  window.addEventListener('load', function () { hook(); hello(); });
})();
