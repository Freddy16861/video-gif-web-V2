/* UI language. English is the default; the choice is remembered per browser and shared by every page.
 *
 * Messages are flat `key: 'text with {vars}'` tables, one file per language (static/js/locales/<code>.js,
 * loaded before this file). A key missing from a language falls back to English.
 *
 * Static markup carries data-i18n / data-i18n-title / data-i18n-aria / data-i18n-placeholder / data-i18n-alt
 * (plus optional data-i18n-vars JSON) and is re-translated in place on change. Dynamic text registers with
 * onLanguageChange() and re-renders itself, so switching never reloads the page or loses its state.
 *
 * The choice is also written to the gifweb-lang cookie: the server translates job progress and errors with it.
 * Console output is deliberately not translated.
 */
(function () {
  'use strict';

  const LOCALES = window.GIFWEB_LOCALES || {};
  const LANGUAGES = [
    { code: 'en', name: 'English' },
    { code: 'zh-CN', name: '简体中文' },
  ].filter((language) => LOCALES[language.code]);

  const DEFAULT_LANGUAGE = 'en';
  const STORAGE_KEY = 'gifweb-lang';
  const COOKIE = 'gifweb-lang';
  const en = LOCALES.en || {};
  const listeners = new Set();

  // localStorage can throw (private windows, blocked site data); the page still works in English.
  const readStored = () => {
    try {
      const stored = localStorage.getItem(STORAGE_KEY);
      return LOCALES[stored] ? stored : DEFAULT_LANGUAGE;
    } catch (_) {
      return DEFAULT_LANGUAGE;
    }
  };

  let current = readStored();

  const applyDocumentLanguage = () => {
    document.documentElement.lang = current;
    document.cookie = `${COOKIE}=${current}; path=/; max-age=31536000; SameSite=Lax`;
  };

  function t(key, vars) {
    const message = (LOCALES[current] || en)[key] ?? en[key];
    if (message === undefined) {
      console.warn(`[i18n] missing key: ${key}`);
      return key;
    }
    if (typeof message === 'function') return message(vars || {});
    return message.replace(/\{(\w+)\}/g, (match, name) => (vars && name in vars ? String(vars[name]) : match));
  }

  // For ids that may or may not have a translation (a model added on the server only).
  function tOr(key, fallback, vars) {
    return key in en ? t(key, vars) : fallback;
  }

  // Dynamic UI text is a string or a thunk; a thunk is re-evaluated on change.
  function text(value) {
    return typeof value === 'function' ? value() : (value ?? '');
  }

  function applyTranslations(root) {
    root.querySelectorAll('[data-i18n], [data-i18n-title], [data-i18n-aria], [data-i18n-placeholder], [data-i18n-alt]').forEach((node) => {
      const vars = node.dataset.i18nVars ? JSON.parse(node.dataset.i18nVars) : undefined;
      if (node.dataset.i18n) node.textContent = t(node.dataset.i18n, vars);
      if (node.dataset.i18nTitle) node.title = t(node.dataset.i18nTitle, vars);
      if (node.dataset.i18nAria) node.setAttribute('aria-label', t(node.dataset.i18nAria, vars));
      if (node.dataset.i18nPlaceholder) node.placeholder = t(node.dataset.i18nPlaceholder, vars);
      if (node.dataset.i18nAlt) node.alt = t(node.dataset.i18nAlt, vars);
    });
  }

  function setLanguage(code) {
    if (code === current || !LOCALES[code]) return;
    current = code;
    try { localStorage.setItem(STORAGE_KEY, code); } catch (_) { /* not remembered; still switches this page */ }
    applyDocumentLanguage();
    applyTranslations(document);
    listeners.forEach((listener) => listener(code));
  }

  function onLanguageChange(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  function createLanguageSelect() {
    const select = document.createElement('select');
    select.className = 'lang-select';
    select.dataset.i18nAria = 'lang.label';
    select.dataset.i18nTitle = 'lang.label';
    LANGUAGES.forEach((language) => select.append(new Option(language.name, language.code)));
    select.value = current;
    select.addEventListener('change', () => setLanguage(select.value));
    onLanguageChange((code) => { select.value = code; });
    return select;
  }

  window.I18n = { t, tOr, text, setLanguage, getLanguage: () => current, onLanguageChange, applyTranslations, createLanguageSelect, LANGUAGES };

  applyDocumentLanguage();
  // The script sits at the end of <body>, so the markup is already parsed.
  document.querySelectorAll('[data-lang-slot]').forEach((slot) => slot.replaceWith(createLanguageSelect()));
  applyTranslations(document);
})();
