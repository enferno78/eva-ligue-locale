// ==UserScript==
// @name         EVA Ligue Locale - remplissage automatique
// @namespace    eva-ligue-locale
// @version      1.2
// @description  Colle le code prepare par EVA Ligue Locale sur Liquipedia EVA. Ne publie jamais rien.
// @match        https://liquipedia.net/eva/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==
(function () {
  'use strict';
  const params = new URLSearchParams(location.search);
  if (params.get('evall') !== '1') return;            // seulement les pages ouvertes par le programme
  const isEdit = params.get('action') === 'edit';
  const isTemplate = /^\/eva\/Special:TeamTemplate/.test(location.pathname);
  if (!isEdit && !isTemplate) return;
  // un lien venu d'ailleurs ne doit pas pouvoir faire coller le presse-papiers dans n'importe quelle page
  const title = (params.get('title') || '').replace(/ /g, '_');
  if (isEdit && !/^(League_Local\/|User:)/.test(title)) return;
  const MAX = 400000;

  function banner(text, withButton) {
    let box = document.getElementById('evall-banner');
    if (!box) {
      box = document.createElement('div');
      box.id = 'evall-banner';
      box.style.cssText = 'position:fixed;bottom:16px;right:16px;z-index:99999;background:#1f6feb;color:#fff;' +
        'padding:10px 14px;border-radius:6px;font:14px sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.4);max-width:380px';
      document.body.appendChild(box);
    }
    box.textContent = text;
    if (withButton) {
      const b = document.createElement('button');
      b.textContent = 'Coller le code EVA';
      b.style.cssText = 'margin-left:10px;padding:4px 8px;cursor:pointer';
      b.addEventListener('click', () => run(true));
      box.appendChild(b);
    }
  }

  function setField(name, value) {
    const i = document.querySelector('input[name="' + name + '"]');
    if (!i) return;
    i.value = String(value || '').slice(0, 200);
    i.dispatchEvent(new Event('input', { bubbles: true }));
    i.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function fillTemplate() {
    const m=location.hash.match(/^#evall=([A-Za-z0-9_-]{1,3000})$/);if(!m){banner('Ouvre ce formulaire depuis EVA Ligue Locale (Remplir sur Liquipedia).');return}let d;try{const b=atob(m[1].replace(/-/g,'+').replace(/_/g,'/'));d=JSON.parse(new TextDecoder().decode(Uint8Array.from(b,c=>c.charCodeAt(0))))}catch(e){banner('Donnees illisibles.');return}history.replaceState(null,'',location.pathname+location.search);const clean=v=>String(v||'').replace(/[<>\[\]{}|#\u0000-\u001f\u007f]/g,'').slice(0,200);const f={wpCreateName:d.name,wpCreateTemplate:d.template,wpCreateBracketName:d.bracket,wpCreateShortName:d.short};let first=null;for(const[n,v]of Object.entries(f)){const i=document.querySelector('input[name="'+n+'"]');if(!i)continue;i.value=clean(v);i.dispatchEvent(new Event('input',{bubbles:true}));i.dispatchEvent(new Event('change',{bubbles:true}));first=first||i}
    if (first) first.scrollIntoView({ block: 'center' });
    banner('Formulaire rempli : verifie, puis clique toi-meme sur "Create templates".');
  }

  async function run(fromClick) {
    if (isTemplate) { fillTemplate(); return; }       // modele d'equipe : valeurs dans l'adresse, pas de presse-papiers
    let t;
    try { t = await navigator.clipboard.readText(); } catch (e) {
      banner('Autorise Liquipedia a lire le presse-papiers, ou clique ici :', true);
      return;
    }
    if (!t || t.length > MAX) { banner('Rien a coller : copie d\'abord le code depuis EVA Ligue Locale.'); return; }
    if (!t.startsWith('{{DISPLAYTITLE:')) { banner('Pas de page EVA dans le presse-papiers.'); return; }
    const box = document.getElementById('wpTextbox1');
    if (!box) return;
    const $ = window.jQuery;
    const ts = $ && $.fn && $.fn.textSelection;
    const current = ts ? $(box).textSelection('getContents') : box.value;
    if (current.trim() && !fromClick) {
      banner('Cette page existe deja : rien n\'a ete remplace. Le code EVA est dans le presse-papiers.', true);
      return;
    }
    if (ts) $(box).textSelection('setContents', t); else box.value = t;
    banner('Code colle. Apercu en cours : verifie, puis publie toi-meme.');
    const preview = document.getElementById('wpPreview');
    if (preview) preview.click();                       // apercu seulement, jamais "Save"
  }

  run(false);
})();
