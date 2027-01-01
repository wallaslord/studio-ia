'use strict';
/* Contenu autonome Phase 22 — tableau de bord en direct.
   SSE /api/events pour l'activité, rafraîchissement périodique des vues.
   Aucun chiffre inventé : tout vient de /api/contenu/*. */
const $ = (s) => document.querySelector(s);
const esc = (t) => String(t ?? '').replace(/[&<>"']/g,
  (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (n) => n === null || n === undefined ? '—'
  : Number(n).toLocaleString('fr-FR');
let etat = null;
const RETOUR_YOUTUBE_BUREAU = 'http:' + '//127.0.0.1:7895';
const RETOUR_YOUTUBE_WEB = RETOUR_YOUTUBE_BUREAU + '/oauth/youtube/callback';
const RETOUR_YOUTUBE = RETOUR_YOUTUBE_BUREAU;
const nomPropre = (n) => String(n ?? '').replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, '').trim();
const initiales = (n) => nomPropre(n).split(/[\s·]+/).filter(Boolean)
  .slice(0, 2).map((m) => m[0]).join('').toUpperCase();

async function api(chemin, options) {
  const r = await fetch(chemin, {headers: {'Content-Type': 'application/json'},
                                 ...options});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    let detail = data.erreur || data.message || data.detail;
    if (Array.isArray(detail)) {
      detail = detail.map((d) => d.msg || d.message || JSON.stringify(d)).join(' · ');
    } else if (detail && typeof detail === 'object') {
      detail = detail.msg || detail.message || JSON.stringify(detail);
    }
    const cause = detail || ('Le serveur a répondu HTTP ' + r.status + '.');
    const erreur = new Error(cause +
      (data.action ? ' → ' + data.action : '') +
      (data.detail_technique ? ' Détail technique journalisé : ' +
        String(data.detail_technique).slice(0, 300) : ''));
    erreur.suggestions = Array.isArray(data.suggestions)
      ? data.suggestions : [];
    throw erreur;
  }
  return data;
}
/* v6.4 : aucun clic sans retour visible. Le message global reste en haut,
   mais un toast fixe et un retour dans le formulaire actif montrent aussi
   le résultat là où Wallas vient de cliquer. */
let formulaireActif = null;
let minuteurToast = null;
function typeMessage(texte) {
  const t = String(texte || '').toLowerCase();
  if (/(erreur|échec|echec|refus|impossible|invalide|introuvable|manque|colle d'abord|http \d|quota temporairement|non connecté|aucune clé)/.test(t)) return 'erreur';
  if (/(enregistré|enregistrée|✓|\bok\b|prêt|prete|prête|terminé|terminée|connecté|connectée|produit|produite|publié|publiée|activé|désactivé|levée|faite|fait\.|créée|ajouté|appliqué|choisie|rafraîchies)/.test(t)) return 'succes';
  return 'info';
}
function retourFormulaire(form, texte, type) {
  if (!form || !texte) return;
  let zone = form.querySelector(':scope > .form-retour');
  if (!zone) {
    zone = document.createElement('p');
    zone.className = 'form-retour';
    zone.setAttribute('role', 'status');
    zone.setAttribute('aria-live', 'polite');
    form.appendChild(zone);
  }
  zone.textContent = texte;
  zone.className = 'form-retour ' + (type || typeMessage(texte));
}
function message(texte, type) {
  const textePropre = String(texte || '');
  const genre = type || typeMessage(textePropre);
  const global = $('#message');
  if (global) global.textContent = textePropre;
  const toast = document.getElementById('toast');
  if (toast && textePropre) {
    toast.textContent = (genre === 'succes' ? '✓ ' : genre === 'erreur' ? '⚠️ ' : '') + textePropre;
    toast.className = 'toast visible ' + genre;
    clearTimeout(minuteurToast);
    minuteurToast = setTimeout(() => { toast.className = 'toast ' + genre; }, 9000);
  }
  if (formulaireActif && textePropre) {
    retourFormulaire(formulaireActif, textePropre, genre);
  }
}
document.addEventListener('submit', (e) => {
  formulaireActif = e.target;
  const bouton = e.target.querySelector('button[type="submit"], button:not([type])');
  retourFormulaire(e.target,
    '⏳ ' + ((bouton && bouton.textContent.trim()) || 'Envoi') + ' en cours…', 'info');
}, true);
document.addEventListener('click', (e) => {
  const bouton = e.target.closest && e.target.closest('button');
  if (bouton && bouton.form) formulaireActif = bouton.form;
}, true);

function rendreAgents() {
  $('#agents').innerHTML = etat.agents.map((a) => `
    <article class="agent-card${a.id === 'cerveau' ? ' cerveau' : ''}">
      <div class="agent-avatar" aria-hidden="true">${esc(initiales(a.nom))}</div>
      <div>
        <div class="agent-tete" style="margin-bottom:4px">
          <h3>${esc(nomPropre(a.nom))}</h3></div>
        <p class="agent-role">${esc(a.role)}</p>
        <p style="margin:12px 0 0"><span class="agent-etape">● ${esc(a.etape)}</span></p>
        <p class="agent-detail" title="${esc(a.detail)}">${esc(a.detail || 'En attente de la prochaine routine.')}</p>
      </div>
    </article>`).join('');
  $('#journal').innerHTML = etat.journal.map((j) => {
    const estErreur = j.niveau === 'erreur' ||
      /echec|erreur/.test(String(j.evenement || ''));
    return `
    <li class="${estErreur ? 'journal-erreur' : ''}"><time>${esc(String(j.date).slice(11, 19))}</time>
    <span><strong>${estErreur ? '⚠️ ' : ''}${esc(j.evenement)}</strong> ${esc(j.cause || j.detail)}
    ${j.action ? `<br><em>Action : ${esc(j.action)}</em>` : ''}
    ${j.detail_technique ? detailTechnique(j) : ''}</span></li>`; }).join('')
    || '<li class="journal-vide">Aucune activité pour le moment : lance un cycle, tes agents se mettent au travail ici.</li>';
}

function barre(nom, b) {
  const pct = b.pourcent === null ? 0 : b.pourcent;
  const valeur = b.valeur === null ? 'donnée absente' : fmt(b.valeur);
  return `<div class="seuil-ligne"><span>${esc(nom)}</span>
    <strong>${valeur} / ${fmt(b.seuil)}${b.atteint ? ' ✓' :
      (b.manquant !== null ? ' · manque ' + fmt(b.manquant) : '')}</strong></div>
    <div class="barre"><div class="${b.atteint ? 'atteint' : ''}" style="width:${pct}%"></div></div>`;
}

function rendreMonetisation() {
  const m = etat.monetisation;
  const noms = {abonnes: 'Abonnés', vues_30_jours: 'Vues 30 jours',
                heures_12_mois: 'Heures 12 mois',
                vues_shorts_90_jours: 'Vues Shorts 90 jours'};
  $('#monetisation').innerHTML = '<div class="monetisation-grid">' +
    Object.entries(m.plateformes).map(([p, info]) => `
    <article class="plateforme-card">
      <div class="plateforme-tete">
        <span class="plateforme-logo ${p}" aria-hidden="true">${p === 'tiktok' ? '♪' : '▶'}</span>
        <div><h3>${p === 'tiktok' ? 'TikTok' : 'YouTube'}</h3>
        <small>${esc(m.seuils[p].programme)} · seuils vérifiés le ${esc(m.seuils.verifie_le)}</small></div>
        <span class="etat-compte ${info.compte_connecte ? 'connecte' : ''}">
          ${info.compte_connecte ? 'Connecté' : 'Non connecté'}</span>
      </div>
      ${Object.entries(info.barres).map(([k, b]) => barre(noms[k] || k, b)).join('')}
      <p class="revenus">${info.revenus === null || info.revenus === undefined
        ? 'En attente du seuil' : fmt(info.revenus) + ' €'}
        <small>${esc(info.revenus_note)} · ${esc(info.source_metriques)}</small></p>
      ${p === 'tiktok' ? `<div class="tiktok-profil" data-tiktok-profil
          role="status" aria-live="polite">
          <p class="note">Profil TikTok : chargement…</p></div>
        <div class="cle-actions"><button class="btn btn-secondaire"
          type="button" data-rafraichir-tiktok-profil>
          Rafraîchir le profil TikTok</button></div>` : ''}
    </article>`).join('') + '</div>';
  rendreProfilTikTok();
}

const STATUT_LABEL = {en_validation: 'En attente de ta validation',
  pret_a_publier: 'Prête à publier', valide: 'Validée',
  publication_en_cours: 'Publication en cours', publie: 'Publiée',
  rejete: 'Rejetée', echec: 'Échec de production'};
function qcOk(v) { return !!(v && v.video && v.video.qc && v.video.qc.ok && v.video.qc.piste_video && v.video.qc.image_visible && v.video.qc.audio_audible !== false && (v.video.qc.visuels_reels || 0) >= 1); }
function fmtDb(x) { return (x === null || x === undefined) ? '-inf' : Number(x).toFixed(1); }
function ligneVolumeQc(qc) {
  if (!qc || qc.volume_moyen_db === undefined) return '';
  return ' · audio ' + (qc.audio_audible ? 'audible' : 'INAUDIBLE') +
    ' (volume moyen ' + fmtDb(qc.volume_moyen_db) + ' dB, max ' +
    fmtDb(qc.volume_max_db) + ' dB' +
    (qc.codec_audio ? ', ' + esc(qc.codec_audio) + ' ' +
      esc(qc.canaux_audio || '') + ' ' + esc(qc.frequence_audio || '') + ' Hz' : '') + ')';
}
function detailTechnique(e) { return e && e.detail_technique ? `<details class="detail-technique"><summary>Détail technique (à copier et envoyer à Bulle)</summary><pre>${esc(e.detail_technique)}</pre></details>` : ''; }

function rendreFile() {
  if (!etat.file.length) {
    $('#file').innerHTML = '<div class="etat-vide"><strong>Aucune vidéo pour le moment</strong>' +
      'Lance un cycle TikTok ou YouTube : tes agents trouvent un sujet, ' +
      'écrivent le script et produisent la vidéo. Elle apparaîtra ici, ' +
      'en attente de ton feu vert.</div>';
    return;
  }
  $('#file').innerHTML = etat.file.map((v) => `
    <article class="video-card">
      <div class="video-miniature">
        ${v.video ? `<video controls preload="metadata"
          src="/api/video/${esc(v.id)}?v=${esc(v.video.produit_le || '')}"></video>` : ''}
      </div>
      <div class="video-corps">
        <h3 title="${esc(v.script.titre)}">${esc(v.script.titre)}</h3>
        <div class="badges">
          <span class="badge ${v.statut === 'publie' ? 'publie' :
            v.statut === 'en_validation' ? 'attente' :
            v.statut === 'echec' || v.statut === 'rejete' ? 'echec' : ''}">
            ${esc(STATUT_LABEL[v.statut] || v.statut)}</span>
          <span class="badge">${v.plateforme === 'tiktok' ? 'TikTok' : 'YouTube'}</span>
          <span class="badge">${fmt(v.script.duree_secondes)} secondes</span>
          ${v.script.duree_cible_secondes ? `<span class="badge">🎯 cible ${esc(v.script.duree_cible_secondes)} s${v.video && v.video.qc && v.video.qc.duree_ecart_pct !== null && v.video.qc.duree_ecart_pct !== undefined ? ' · écart ' + esc(v.video.qc.duree_ecart_pct) + ' %' : ''}</span>` : ''}
          ${v.script.sujet_verrouille ? `<span class="badge">🔒 ${esc(v.script.sujet_verrouille)}</span>` : ''}
          ${v.script.style_cinema ? `<span class="badge">🎬 ${esc(v.script.style_cinema)}${v.script.mode_film ? ' · mode film' : ''}</span>` : ''}
        </div>
        <p class="video-accroche"><strong>Accroche :</strong> ${esc(v.script.accroche || '')}</p>
        ${v.erreur_production ? `<p class="erreur-production" role="alert">
          <strong>Production échouée :</strong> ${esc(v.erreur_production.message)}
          <br>La vidéo n'a pas été présentée comme prête et ne sera pas
          publiée. Réessaie la production.</p>
          ${detailTechnique(v.erreur_production)}` : ''}
        ${v.video && v.video.qc ? `<p class="note">Contrôle qualité :
          piste vidéo ${v.video.qc.piste_video ? 'oui' : 'non'} ·
          image visible ${v.video.qc.image_visible ? 'oui' : 'non'}${ligneVolumeQc(v.video.qc)} ·
          ${esc(v.video.qc.format || '')} ·
          visuels réels licenciés : ${fmt(v.video.qc.visuels_reels || 0)} ·
          sources : ${esc((v.video.qc.sources_visuels || []).join(', ') || '—')}</p>
          ${v.credits_medias && v.credits_medias.length ? `<details class="detail-technique"><summary>Crédits et licences des visuels</summary><pre>${esc(v.credits_medias.map((c) => `${c.attribution || ''} · ${c.licence || ''} · ${c.page || ''}`).join('\n'))}</pre></details>` : ''}` : ''}
        <p class="video-tags">${esc((v.script.hashtags || []).join(' '))}</p>
        <div class="video-actions">
          ${v.statut === 'en_validation' && qcOk(v) ?
            `<button class="btn btn-principal" data-action="valider" data-id="${v.id}">Valider</button>
             <button class="btn btn-secondaire" data-action="rejeter" data-id="${v.id}">Rejeter</button>` : ''}
          ${(!v.video || v.statut === 'echec') && v.statut !== 'rejete' ?
            `<button class="btn btn-secondaire" data-action="produire" data-id="${v.id}">${v.erreur_production || v.statut === 'echec' ? 'Réessayer la production' : 'Produire la vidéo'}</button>` : ''}
          ${qcOk(v) && v.statut === 'pret_a_publier' ?
            `<button class="btn btn-principal" data-action="publier" data-id="${v.id}">Publier maintenant</button>` : ''}
          ${qcOk(v) ? `<button class="btn btn-discret" data-versions="${v.id}">Produire 9:16 + 16:9</button>
            <button class="btn btn-discret" data-descriptions="${v.id}">Descriptions par plateforme</button>` : ''}
        </div>
        ${qcOk(v) && v.statut === 'pret_a_publier' ? `
        <div class="meta-publication">
          <strong>Publier aussi sur Instagram / Facebook</strong>
          <p class="note">Facebook Reels (90 s max) envoie le fichier directement.
            Instagram exige une URL publique HTTPS de la vidéo : colle-la ici.
            Aucun faux envoi si elle manque.</p>
          <label>URL publique HTTPS de la vidéo (Instagram, Facebook longue)
            <input type="url" data-meta-url="${esc(v.id)}"
              placeholder="URL publique HTTPS de la vidéo .mp4" autocomplete="off"></label>
          <div class="cle-actions">
            <button class="btn btn-secondaire" data-meta-publier="instagram" data-id="${esc(v.id)}">Publier sur Instagram</button>
            <button class="btn btn-secondaire" data-meta-publier="facebook" data-id="${esc(v.id)}">Publier sur Facebook</button>
          </div>
          <p class="note">Publications déjà faites : ${esc(Object.keys(v.publications || {}).join(', ') || 'aucune')}</p>
        </div>` : ''}
      </div>
      <div class="video-vues"><strong>${v.vues === null || v.vues === undefined
          ? '—' : fmt(v.vues)}</strong>
        <small>vues${v.vues_maj_le ? ' · maj ' +
          esc(String(v.vues_maj_le).slice(11, 19)) : ''}</small></div>
    </article>`).join('');
  document.querySelectorAll('[data-action]').forEach((b) =>
    b.addEventListener('click', () => actionVideo(b.dataset.action, b.dataset.id)));
  document.querySelectorAll('[data-versions]').forEach((b) =>
    b.addEventListener('click', async () => {
      try { message('Production des versions 9:16 et 16:9…');
        await api('/api/produire-versions/' + b.dataset.versions,
                  {method: 'POST', body: '{}'});
        message('Versions produites et contrôlées.'); await charger();
      } catch (e) { message(e.message); }
    }));
  document.querySelectorAll('[data-descriptions]').forEach((b) =>
    b.addEventListener('click', async () => {
      try { const r = await api('/api/descriptions/' + b.dataset.descriptions);
        message(Object.entries(r.descriptions).map(([p, d]) =>
          p + ' : ' + d).join(' — '));
      } catch (e) { message(e.message); }
    }));
  document.querySelectorAll('[data-meta-url]').forEach((input) => {
    input.value = (window.__metaUrls || {})[input.dataset.metaUrl] || '';
    input.addEventListener('input', () => {
      window.__metaUrls = window.__metaUrls || {};
      window.__metaUrls[input.dataset.metaUrl] = input.value;
    });
  });
  document.querySelectorAll('[data-meta-publier]').forEach((b) =>
    b.addEventListener('click', async () => {
      const plateforme = b.dataset.metaPublier;
      const input = document.querySelector(
        `[data-meta-url="${b.dataset.id}"]`);
      if (!confirm('Publier cette vidéo sur ' + plateforme +
          ' via l\'API officielle Meta ?')) return;
      try {
        message('Publication ' + plateforme + ' en cours…');
        const r = await api('/api/publier-meta/' + b.dataset.id,
          {method: 'POST', body: JSON.stringify({
            plateforme, video_url: input ? input.value.trim() : ''})});
        message(r.message || 'Publiée.'); await charger();
      } catch (e) { message(e.message); }
    }));
}


function rendreDemarrage() {
  const zone = document.getElementById('demarrage-liste');
  if (!zone || !etat.demarrage) return;
  zone.innerHTML = etat.demarrage.map((e) => `
    <li class="demarrage-etape ${e.fait ? 'fait' : ''}">
      <span class="numero">${e.fait ? '✓' : esc(e.numero)}</span>
      <h3>${esc(e.titre)}</h3><p>${esc(e.detail)}</p>
      ${e.action === 'tester-production'
        ? `<button class="btn ${e.fait ? 'btn-secondaire' : 'btn-principal'}"
             data-demarrage-test>${e.fait ? 'Retester la vidéo' : esc(e.bouton)}</button>`
        : `<a class="btn ${e.fait ? 'btn-secondaire' : 'btn-principal'}"
             href="${esc(e.lien)}">${e.fait ? 'Ouvrir' : esc(e.bouton)}</a>`}
    </li>`).join('');
  zone.querySelectorAll('[data-demarrage-test]').forEach((b) =>
    b.addEventListener('click', async () => {
      try {
        message('Test réel de production vidéo en cours…');
        const r = await api('/api/test-production',
          {method: 'POST', body: '{}'});
        message(r.message || 'Production vidéo OK.');
        await charger();
      } catch (e) { message(e.message); await charger(); }
    }));
}

function retourCle(service, texte, type) {
  window.__clesRetours = window.__clesRetours || {};
  if (texte) window.__clesRetours[service] = {texte, type: type || typeMessage(texte)};
  else delete window.__clesRetours[service];
  const zone = document.querySelector(`[data-cle-retour="${service}"]`);
  if (zone && texte) {
    zone.textContent = texte;
    zone.className = 'cle-retour ' + (type || typeMessage(texte));
    zone.hidden = false;
  }
}


/* v6.5 : YouTube en un clic — import du fichier Google, aucun
   copier-coller d'ID/secret, autorisation avec retour automatique. */
function libelleTypeClientGoogle(type) {
  if (type === 'bureau') return 'Application de bureau ✓ (mode Bureau)';
  if (type === 'web') return 'Application Web ✓ (mode Web)';
  return 'à vérifier : réimporte le même fichier Google ici';
}
function rendreDiagnosticYoutube(connexion) {
  const version = (connexion && connexion.version) ||
    (etat && etat.version) ||
    ((document.querySelector('[data-studio-version]') || {}).textContent || 'v?').replace(/^v/, '');
  const type = connexion && (connexion.client_type ||
    connexion.youtube_client_type);
  const retour = (connexion && connexion.redirect_uri) ||
    (type === 'web' ? RETOUR_YOUTUBE_WEB : RETOUR_YOUTUBE_BUREAU);
  document.querySelectorAll('[data-studio-version]').forEach((e) => {
    e.textContent = 'v' + version;
  });
  document.querySelectorAll('[data-youtube-client-type]').forEach((e) => {
    e.textContent = libelleTypeClientGoogle(type);
  });
  document.querySelectorAll('[data-youtube-redirect]').forEach((e) => {
    e.textContent = retour;
  });
  document.querySelectorAll('[data-youtube-diagnostic]').forEach((e) => {
    e.innerHTML = 'Diagnostic OAuth · studio <strong>v' + esc(version) +
      '</strong> · adresse de retour envoyée à Google : <code>' +
      esc(retour) + '</code> · type de fichier Google : <strong>' +
      esc(libelleTypeClientGoogle(type)) + '</strong> · mode <strong>' +
      esc(type === 'web' ? 'Web' : 'Bureau') + '</strong>';
    e.classList.remove('erreur');
  });
}
function retourYoutube(texte, type) {
  document.querySelectorAll('[data-retour-youtube]').forEach((zone) => {
    zone.textContent = texte;
    zone.className = 'cle-retour ' + (type || typeMessage(texte));
    zone.hidden = false;
  });
  if (texte) retourCle('youtube', texte, type);
}
async function importerFichierIdentifiants(service, fichier) {
  if (!fichier) return;
  const nom = service === 'youtube' ? 'YouTube' : 'TikTok';
  const texteAttente = '⏳ Lecture locale du fichier ' + nom +
    '… aucun secret ne sera réaffiché.';
  if (service === 'youtube') retourYoutube(texteAttente, 'info');
  else retourCle(service, texteAttente, 'info');
  message(texteAttente, 'info');
  try {
    if (fichier.size > 200000) {
      throw new Error('Fichier trop gros : choisis le petit fichier JSON ' +
        'téléchargé depuis Google (client_secret…json).');
    }
    const contenu = await fichier.text();
    const r = await api(service === 'youtube'
      ? '/api/youtube/importer-client-secret'
      : '/api/identifiants/importer', {
      method: 'POST',
      body: JSON.stringify({service, nom_fichier: fichier.name, contenu})});
    etat.cles_api = r.cles_api; etat.demarrage = r.demarrage;
    if (r.youtube_connexion) etat.youtube_connexion = r.youtube_connexion;
    if (r.version) etat.version = r.version;
    const texte = r.message || ('✅ ' + nom + ' configuré.');
    const genre = 'succes';
    rendreDemarrage(); rendreClesApi(true);
    rendreDiagnosticYoutube(etat.youtube_connexion);
    if (service === 'youtube') retourYoutube(texte, genre);
    else retourCle(service, texte, genre);
    message(texte, genre);
    const autoriser = document.querySelector('[data-autoriser-youtube]');
    if (service === 'youtube' && autoriser) {
      autoriser.focus({preventScroll: true});
      autoriser.scrollIntoView({behavior: 'smooth', block: 'center'});
    }
  } catch (e) {
    const texte = '⚠️ ' + e.message;
    if (service === 'youtube') retourYoutube(texte, 'erreur');
    else retourCle(service, texte, 'erreur');
    message(e.message, 'erreur');
  }
}
function brancherImportYoutube(racine) {
  const zone = racine || document;
  zone.querySelectorAll('[data-import-youtube]').forEach((input) => {
    if (input.dataset.branche) return;
    input.dataset.branche = '1';
    input.addEventListener('change', () => {
      importerFichierIdentifiants('youtube', input.files[0]);
      input.value = '';
    });
  });
  zone.querySelectorAll('[data-zone-import-youtube]').forEach((drop) => {
    if (drop.dataset.branche) return;
    drop.dataset.branche = '1';
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.add('survol');
    }));
    ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.remove('survol');
    }));
    drop.addEventListener('drop', (e) => {
      const fichier = e.dataTransfer && e.dataTransfer.files[0];
      importerFichierIdentifiants('youtube', fichier);
    });
  });
  zone.querySelectorAll('[data-autoriser-youtube]').forEach((b) => {
    if (b.dataset.branche) return;
    b.dataset.branche = '1';
    b.addEventListener('click', async () => {
      b.disabled = true;
      const ancien = b.textContent;
      b.textContent = 'Ouverture de Google…';
      try {
        const r = await api('/api/youtube/autorisation');
        if (![RETOUR_YOUTUBE_BUREAU, RETOUR_YOUTUBE_WEB]
            .includes(r.redirect_uri)) {
          throw new Error('Ancien serveur détecté : adresse de retour ' +
            (r.redirect_uri || 'absente') + ' inconnue. Réinstalle la ' +
            'la dernière version et vérifie la version en haut de la page.');
        }
        rendreDiagnosticYoutube(r);
        retourYoutube(r.message || ('Google officiel ouvert : choisis ta ' +
          'chaîne, accepte, puis reviens ici. Aucun code à copier.'), 'info');
        message('Autorise ta chaîne sur l’écran Google officiel, puis reviens ici.', 'info');
        window.open(r.url, '_blank', 'noopener');
      } catch (e) {
        retourYoutube('⚠️ ' + e.message, 'erreur');
        message(e.message, 'erreur');
      } finally {
        b.disabled = false; b.textContent = ancien;
      }
    });
  });
  zone.querySelectorAll('[data-tester-youtube]').forEach((b) => {
    if (b.dataset.branche) return;
    b.dataset.branche = '1';
    b.addEventListener('click', async () => {
      b.disabled = true;
      const ancien = b.textContent;
      b.textContent = 'Test en cours…';
      retourYoutube('⏳ Test de la connexion YouTube…', 'info');
      try {
        const r = await api('/api/youtube/tester-connexion',
          {method: 'POST', body: '{}'});
        etat.cles_api = r.cles_api; etat.demarrage = r.demarrage;
        rendreDemarrage(); rendreClesApi(true);
        retourYoutube(r.message || '✅ Connexion YouTube OK.', 'succes');
        message(r.message || 'Connexion YouTube OK.', 'succes');
      } catch (e) {
        retourYoutube('⚠️ ' + e.message, 'erreur');
        message(e.message, 'erreur');
      } finally {
        b.disabled = false; b.textContent = ancien;
      }
    });
  });
}
function brancherImportOauth() {
  const input = document.querySelector('[data-import-oauth]');
  const drop = document.querySelector('[data-zone-import-oauth]');
  const serviceChoisi = () => {
    const select = document.querySelector('#form-oauth [name="plateforme"]');
    return select ? select.value : 'youtube';
  };
  if (input && !input.dataset.branche) {
    input.dataset.branche = '1';
    input.addEventListener('change', () => {
      importerFichierIdentifiants(serviceChoisi(), input.files[0]);
      input.value = '';
    });
  }
  if (drop && !drop.dataset.branche) {
    drop.dataset.branche = '1';
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.add('survol');
    }));
    ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.remove('survol');
    }));
    drop.addEventListener('drop', (e) => {
      importerFichierIdentifiants(serviceChoisi(),
        e.dataTransfer && e.dataTransfer.files[0]);
    });
  }
}

function rendreClesApi(force) {
  const zone = document.getElementById('cles-api-liste');
  if (!zone || !etat.cles_api) return;
  const actif = document.activeElement;
  if (!force && actif && zone.contains(actif) && actif.value) return;
  const saisies = window.__clesSaisies || {};
  const retours = window.__clesRetours || {};
  zone.innerHTML = etat.cles_api.map((c) => {
    const test = c.dernier_test;
    const retour = retours[c.service];
    const resultat = test
      ? `<p class="cle-resultat ${test.ok ? 'ok' : 'echec'}">
           ${test.ok ? '✅' : '⚠️'} ${esc(test.message)}
           <br><small>Test du ${esc(String(test.date || '').slice(0, 16).replace('T', ' '))}</small></p>`
      : c.configuree
        ? `<p class="cle-resultat ok">✅ Clé enregistrée ✓ dans le coffre local.
             Elle n'est jamais réaffichée. Clique maintenant « Tester la clé »
             pour passer en « Connecté ».</p>`
        : `<p class="cle-resultat">Pas encore de clé enregistrée. Colle ta clé
             ci-dessous, clique Enregistrer, puis « Tester la clé ».</p>`;
    const etatLabel = c.connectee ? '● Connecté'
      : c.configuree ? '◐ Enregistrée, à tester' : '○ Non connecté';
    const etatClasse = c.connectee ? 'connecte'
      : c.configuree ? 'enregistree' : '';
    return `
    <article class="cle-api-card ${c.connectee ? 'connectee' : c.configuree ? 'enregistree' : ''}"
      id="cle-${esc(c.service)}">
      <div class="connecteur-tete"><h3>${esc(c.nom)}</h3>
        <span class="etat-connexion ${etatClasse}">${etatLabel}</span></div>
      <p class="sert-a">${esc(c.sert_a)}</p>
      <ol>${(c.etapes || []).map((e) => `<li>${esc(e)}</li>`).join('')}</ol>
      ${c.service === 'youtube' ? `
      <div class="youtube-un-clic youtube-un-clic-carte">
        <strong>▶ YouTube en un clic — aucun copier-coller</strong>
        <ol class="etapes-simples">
          <li><strong>1. Télécharger au format JSON</strong> dans Google.</li>
          <li><strong>2. Importer ici</strong> le fichier client_secret…json.</li>
          <li><strong>3. Autoriser ma chaîne</strong>, puis revenir ici.</li>
        </ol>
        <div class="zone-import" data-zone-import-youtube tabindex="0">
          <p><strong>Glisse le fichier Google ici</strong> ou clique :</p>
          <label class="btn btn-principal btn-import-google">
            Importer le fichier Google (client_secret.json)
            <input type="file" accept=".json,application/json"
              data-import-youtube hidden>
          </label>
        </div>
        <p class="youtube-diagnostic"
          data-youtube-diagnostic role="status">
          Diagnostic OAuth · studio <strong>v${esc(c.studio_version || (etat && etat.version) || '?')}</strong> ·
          adresse de retour envoyée à Google :
          <code>${esc(c.youtube_redirect_uri || RETOUR_YOUTUBE)}</code> ·
          type de fichier Google :
          <strong data-youtube-client-type>${esc(libelleTypeClientGoogle(c.youtube_client_type))}</strong>
          · mode <strong>${c.youtube_client_type === 'web' ? 'Web' : 'Bureau'}</strong>
        </p>
        <p class="cle-retour" data-retour-youtube role="status"
          aria-live="polite" hidden></p>
        <div class="cle-actions">
          <button type="button" class="btn btn-principal"
            data-autoriser-youtube ${c.oauth_configure ? '' : 'disabled'}>
            Autoriser ma chaîne</button>
          <button type="button" class="btn btn-secondaire"
            data-tester-youtube>Tester la connexion YouTube</button>
        </div>
        <p class="note">${c.chaine_connectee
          ? '✅ Chaîne connectée : renouvellement automatique actif.'
          : c.oauth_configure
              ? '✅ YouTube configuré : il ne reste que « Autoriser ma chaîne ».'
              : 'Après import du fichier Google Web ou Bureau, le bouton « Autoriser ma chaîne » s’active.'}</p>
      </div>` : ''}
      <a class="btn btn-secondaire" href="${esc(c.url_obtenir)}"
        target="_blank" rel="noopener">${esc(c.libelle_obtenir)} ↗</a>
      <label>${esc(c.libelle_cle)}
        <input type="password" autocomplete="off" spellcheck="false"
          data-cle-secret="${esc(c.service)}"
          placeholder="${c.configuree ? 'Déjà enregistrée ✓ — colle ici seulement pour remplacer' : 'Colle ta clé ici'}"
          value="${esc(saisies[c.service + ':cle'] || '')}"></label>
      ${c.champ_id ? `<label>${esc(c.libelle_id)}
        <input type="text" autocomplete="off" spellcheck="false"
          data-cle-id="${esc(c.service)}"
          placeholder="${c.id_configure ? 'ID déjà enregistré ✓ — remplace si besoin' : 'Colle l’ID ici'}"
          value="${esc(saisies[c.service + ':id'] || '')}"></label>` : ''}
      ${resultat}
      <p class="cle-retour ${retour ? esc(retour.type) : ''}"
        data-cle-retour="${esc(c.service)}" role="status" aria-live="polite"
        ${retour ? '' : 'hidden'}>${retour ? esc(retour.texte) : ''}</p>
      <div class="cle-actions">
        <button type="button" class="btn btn-principal" data-cle-enregistrer="${esc(c.service)}">Enregistrer</button>
        <button type="button" class="btn ${c.configuree && !c.connectee ? 'btn-principal btn-tester-pret' : 'btn-secondaire'}"
          data-cle-tester="${esc(c.service)}">Tester la clé</button>
      </div>
    </article>`;
  }).join('');
  zone.querySelectorAll('[data-cle-secret], [data-cle-id]').forEach((input) => {
    input.addEventListener('input', () => {
      window.__clesSaisies = window.__clesSaisies || {};
      const service = input.dataset.cleSecret || input.dataset.cleId;
      const type = input.dataset.cleSecret ? 'cle' : 'id';
      window.__clesSaisies[service + ':' + type] = input.value;
      if (input.value) retourCle(service, '', 'info');
    });
  });
  zone.querySelectorAll('[data-cle-enregistrer]').forEach((b) =>
    b.addEventListener('click', async () => {
      const service = b.dataset.cleEnregistrer;
      const carte = etat.cles_api.find((c) => c.service === service) || {};
      const secret = zone.querySelector(`[data-cle-secret="${service}"]`);
      const identifiant = zone.querySelector(`[data-cle-id="${service}"]`);
      const valeurCle = secret.value.trim();
      const valeurId = identifiant ? identifiant.value.trim() : '';
      if (!valeurCle && !valeurId) {
        const texte = carte.configuree
          ? '⚠️ Aucune nouvelle clé collée : colle la clé à remplacer, ou clique « Tester la clé » pour vérifier celle déjà enregistrée.'
          : '⚠️ Colle d’abord ta clé dans le champ ci-dessus, puis clique Enregistrer.';
        retourCle(service, texte, 'erreur'); message(texte, 'erreur');
        secret.focus(); return;
      }
      if (carte.champ_id && !valeurId && !carte.id_configure) {
        const texte = '⚠️ Il manque aussi l’ID dans le deuxième champ : colle-le, puis clique Enregistrer.';
        retourCle(service, texte, 'erreur'); message(texte, 'erreur');
        identifiant.focus(); return;
      }
      const boutons = zone.querySelectorAll(
        `[data-cle-enregistrer="${service}"], [data-cle-tester="${service}"]`);
      boutons.forEach((x) => { x.disabled = true; });
      b.textContent = 'Enregistrement…';
      retourCle(service, '⏳ Enregistrement de la clé dans le coffre local…', 'info');
      message('Enregistrement de la clé ' + (carte.nom || service) + '…', 'info');
      try {
        const r = await api('/api/cles', {method: 'POST',
          body: JSON.stringify({service, cle: valeurCle,
            identifiant: valeurId})});
        if (window.__clesSaisies) {
          delete window.__clesSaisies[service + ':cle'];
          delete window.__clesSaisies[service + ':id'];
        }
        etat.cles_api = r.cles_api; etat.demarrage = r.demarrage;
        const texte = r.message || ('Clé ' + (carte.nom || service) + ' enregistrée ✓');
        retourCle(service, '✅ ' + texte, 'succes');
        rendreDemarrage(); rendreClesApi(true);
        message(texte, 'succes');
        const tester = document.querySelector(`[data-cle-tester="${service}"]`);
        if (tester) tester.focus({preventScroll: true});
      } catch (e) {
        retourCle(service, '⚠️ ' + e.message, 'erreur');
        message(e.message, 'erreur');
        boutons.forEach((x) => { x.disabled = false; });
        b.textContent = 'Enregistrer';
        secret.focus();
      }
    }));
  zone.querySelectorAll('[data-cle-tester]').forEach((b) =>
    b.addEventListener('click', async () => {
      const service = b.dataset.cleTester;
      const carte = etat.cles_api.find((c) => c.service === service) || {};
      const secret = zone.querySelector(`[data-cle-secret="${service}"]`);
      if (!carte.configuree && !(secret && secret.value.trim())) {
        const texte = '⚠️ Aucune clé à tester : colle ta clé ci-dessus, clique Enregistrer, puis Tester la clé.';
        retourCle(service, texte, 'erreur'); message(texte, 'erreur');
        if (secret) secret.focus();
        return;
      }
      if (secret && secret.value.trim()) {
        const texte = '⚠️ Tu as collé une clé pas encore enregistrée : clique d’abord Enregistrer, puis Tester la clé.';
        retourCle(service, texte, 'erreur'); message(texte, 'erreur');
        return;
      }
      const boutons = zone.querySelectorAll(
        `[data-cle-enregistrer="${service}"], [data-cle-tester="${service}"]`);
      boutons.forEach((x) => { x.disabled = true; });
      b.textContent = 'Test en cours…';
      retourCle(service, '⏳ Test de la clé auprès du service officiel…', 'info');
      message('Test de la clé ' + (carte.nom || service) + ' en cours…', 'info');
      try {
        const r = await api('/api/cles/tester', {method: 'POST',
          body: JSON.stringify({service})});
        etat.cles_api = r.cles_api; etat.demarrage = r.demarrage;
        const texte = r.message || (r.ok ? 'Clé OK ✓' : 'Test refusé.');
        retourCle(service, (r.ok ? '✅ ' : '⚠️ ') + texte,
                  r.ok ? 'succes' : 'erreur');
        rendreDemarrage(); rendreClesApi(true);
        message(texte, r.ok ? 'succes' : 'erreur');
      } catch (e) {
        retourCle(service, '⚠️ ' + e.message, 'erreur');
        message(e.message, 'erreur');
        boutons.forEach((x) => { x.disabled = false; });
        b.textContent = 'Tester la clé';
      }
    }));
  brancherImportYoutube(zone);
}

function rendreGuide() {
  $('#guide').innerHTML = Object.entries(etat.guide_connexion).map(([p, etapes]) => `
    <div class="guide-plateforme">
      <div class="guide-tete">
        <span class="plateforme-logo ${p}" aria-hidden="true">${p === 'tiktok' ? '♪' : '▶'}</span>
        <h3>${p === 'tiktok' ? 'TikTok' : 'YouTube'}</h3>
        <span class="etat-compte ${etat.comptes[p].configured ? 'connecte' : ''}">
          ${etat.comptes[p].configured ? 'Connecté' : 'Non connecté'}</span>
      </div>
      <ol>${etapes.map((e) => `<li>${esc(e)}</li>`).join('')}</ol>
    </div>`).join('');
}

function rendreKpiEtCourbe() {
  const publiees = etat.file.filter((v) => v.statut === 'publie');
  const vues = publiees.reduce((s, v) => s + (Number(v.vues) || 0), 0);
  const attente = etat.file.filter((v) => v.statut === 'en_validation').length;
  const hist = etat.historique_metriques || [];
  const dernier = (p) => [...hist].reverse().find((m) => m.plateforme === p);
  const tt = dernier('tiktok'), yt = dernier('youtube');
  const icones = ['▶','↗','◎','◷']; const classes = ['turquoise','violet','rouge','or'];
  const kpi = [
    ['Vidéos publiées', fmt(publiees.length), 'sur tes comptes'],
    ['Vues connues', publiees.some((v) => v.vues !== null && v.vues !== undefined) ? fmt(vues) : '—', 'chiffres réels uniquement'],
    ['Abonnés TikTok', tt ? fmt(tt.abonnes) : '—', 'seuil monétisation : 10 000'],
    ['En attente', fmt(attente), attente ? 'vidéo(s) à valider' : 'rien à valider'],
  ];
  $('#kpi').innerHTML = kpi.map(([nom, val, detail], i) =>
    `<div class="kpi-card ${classes[i]}"><span class="kpi-icone">${icones[i]}</span><span>${esc(nom)}</span><strong>${esc(val)}</strong><small>${esc(detail)}</small></div>`).join('');
  const nav = $('#nav-attente');
  if (nav) { nav.hidden = !attente; nav.textContent = attente; }
  const canvas = $('#courbe-vues'), ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  const series = [['tiktok', '#19f2e6'], ['youtube', '#ff2e63']].map(([p, couleur]) => ({
    p, couleur, points: hist.filter((m) => m.plateforme === p)
      .map((m) => Number(m.vues_30_jours) || 0)}));
  const max = Math.max(1, ...series.flatMap((s) => s.points));
  ctx.strokeStyle = 'rgba(255,255,255,.07)';
  for (let i = 1; i <= 3; i++) { ctx.beginPath(); ctx.moveTo(0, H * i / 4);
    ctx.lineTo(W, H * i / 4); ctx.stroke(); }
  let trace = false;
  for (const s of series) {
    if (s.points.length < 2) continue;
    trace = true;
    ctx.strokeStyle = s.couleur; ctx.lineWidth = 3.5; ctx.shadowColor = s.couleur; ctx.shadowBlur = 12; ctx.beginPath();
    s.points.forEach((v, i) => {
      const x = 30 + i * (W - 60) / (s.points.length - 1);
      const y = H - 25 - (v / max) * (H - 50);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.stroke();
    ctx.shadowBlur = 0;
    const grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, s.couleur + '55'); grad.addColorStop(1, s.couleur + '00');
    ctx.lineTo(30 + (s.points.length - 1) * (W - 60) / (s.points.length - 1), H - 25);
    ctx.lineTo(30, H - 25); ctx.closePath(); ctx.fillStyle = grad; ctx.fill();
    ctx.fillStyle = s.couleur; ctx.font = 'bold 15px system-ui';
    ctx.fillText(s.p + ' · vues 30 j', 34, s.p === 'tiktok' ? 26 : 48);
  }
  $('#courbe-note').textContent = trace
    ? 'Courbe construite uniquement avec tes chiffres réels enregistrés.'
    : 'Pas encore assez d’historique réel pour tracer une courbe : connecte tes comptes ou saisis tes chiffres, la courbe apparaîtra ici.';
}

function rendreDirect() {
  const jours = Array.from({length: 12}, (_, i) => {
    const d = new Date(); d.setHours(0,0,0,0); d.setDate(d.getDate() - (11 - i));
    return {cle: d.toISOString().slice(0,10), label: d.toLocaleDateString('fr-FR',{day:'numeric'}), n: 0};
  });
  for (const j of etat.journal || []) {
    const jour = jours.find((x) => x.cle === String(j.date).slice(0,10));
    if (jour) jour.n += 1;
  }
  const max = Math.max(1, ...jours.map((j) => j.n));
  $('#activite-barres').innerHTML = jours.map((j) =>
    `<div class="activite-col" title="${j.n} événement(s)"><span style="height:${Math.max(4, j.n / max * 100)}%"></span><small>${esc(j.label)}</small></div>`).join('');
  const total = jours.reduce((s,j)=>s+j.n,0);
  $('#activite-note').textContent = total ? total + ' événement(s) réel(s) dans le journal.' : 'Aucune activité réelle sur la période : les barres se rempliront quand tes agents travailleront.';
  const p = etat.monetisation.plateformes;
  const tt = p.tiktok.revenus, yt = p.youtube.revenus;
  const vals = [tt, yt].filter((v)=>v !== null && v !== undefined).map(Number);
  const somme = vals.length ? vals.reduce((a,b)=>a+b,0) : null;
  $('#revenus-total').textContent = somme === null ? '—' : fmt(somme) + ' €';
  $('#revenus-tiktok').textContent = tt === null || tt === undefined ? 'en attente' : fmt(tt) + ' €';
  $('#revenus-youtube').textContent = yt === null || yt === undefined ? 'en attente' : fmt(yt) + ' €';
  const part = somme && tt ? Math.round(Number(tt) / somme * 360) : 0;
  $('#revenus-ring').style.background = somme === null
    ? 'conic-gradient(#3b1470 0 55%, #123b4a 55% 82%, #4a1230 82% 100%)'
    : `conic-gradient(#19f2e6 0 ${part}deg, #ff2e63 ${part}deg 360deg)`;
  $('#revenus-note').textContent = somme === null ? 'En attente du seuil : aucun revenu inventé.' : 'Répartition calculée uniquement avec les revenus réels enregistrés.';
  const pourcents = Object.values(p).flatMap((info)=>Object.values(info.barres).map((b)=>b.pourcent || 0));
  const objectif = pourcents.length ? Math.min(100, Math.max(...pourcents)) : 0;
  $('#objectif-barre').style.width = objectif + '%';
  $('#objectif-note').textContent = 'Meilleure progression réelle vers un seuil : ' + objectif.toLocaleString('fr-FR') + ' %.';
  majCompteur();
}
function majCompteur() {
  if (!etat || !$('#compteur-routine')) return;
  const candidates = Object.entries(etat.prochaines_executions || {})
    .map(([p,d])=>[p,new Date(String(d).replace(' ','T'))]).filter(([,d])=>!isNaN(d));
  if (!candidates.length) { $('#compteur-label').textContent='Prochaine routine non planifiée'; return; }
  candidates.sort((a,b)=>a[1]-b[1]);
  const [plateforme, date] = candidates[0];
  let reste = Math.max(0, Math.floor((date - new Date()) / 1000));
  const h = String(Math.floor(reste/3600)).padStart(2,'0');
  const m = String(Math.floor(reste%3600/60)).padStart(2,'0');
  const sec = String(reste%60).padStart(2,'0');
  $('#compteur-label').textContent = 'Prochain cycle ' + (plateforme === 'tiktok' ? 'TikTok' : 'YouTube') + ' · ' + date.toLocaleString('fr-FR');
  $('#compteur-routine').textContent = `${h}:${m}:${sec}`;
}
setInterval(majCompteur, 1000);


function rendreQuotasOutils() {
  const q = etat.quotas || {}; const tt = q.tiktok || {}; const yt = q.youtube || {};
  const el = $('#quotas-publication');
  if (el) el.innerHTML = `
    <article class="connecteur-card"><h3>Quota TikTok estimé</h3>
      <p>Mode : <strong>${esc(tt.mode || 'brouillon')}</strong> · audit : ${tt.audit_ok ? 'passé' : 'non passé'}</p>
      <p>Brouillons restants/24 h : <strong>${esc(tt.brouillons_restants_estimes ?? '—')}</strong> / 5 ·
         Direct restants estimés : <strong>${esc(tt.direct_restants_estimes ?? '—')}</strong> / ~15</p>
      <p class="note">${esc(tt.note || '')}</p></article>
    <article class="connecteur-card"><h3>Quota YouTube gratuit estimé</h3>
      <p>Uploads restants aujourd'hui : <strong>${esc(yt.uploads_restants_estimes ?? '—')}</strong> / 100 ·
         Unités restantes : <strong>${esc(yt.unites_restantes_estimees ?? '—')}</strong> / 10 000</p>
      <p class="note">${esc(yt.note || '')} Reset : ${esc(yt.reset || '')}.</p></article>`;
  const og = $('#outils-github');
  if (og) og.innerHTML = (etat.outils_github || []).map((o) => `
    <article class="connecteur-card"><div class="connecteur-tete"><h3>${esc(o.nom)}</h3>
    <span class="badge">${esc(o.decision)}</span></div><p>${esc(o.apport)}</p>
    <dl><dt>Coût / limites</dt><dd>${esc(o.cout)}</dd>
    <dt>Licence / CGU</dt><dd>${esc(o.licence)}</dd>
    ${o.url ? `<dt>Source</dt><dd><a href="${esc(o.url)}" target="_blank" rel="noopener">Voir la source</a></dd>` : ''}</dl></article>`).join('');
  const form = $('#form-mode-publication');
  if (form && etat.reglages) {
    form.tiktok_mode.value = etat.reglages.tiktok_mode || 'brouillon';
    form.tiktok_audit_ok.checked = !!etat.reglages.tiktok_audit_ok;
    form.youtube_programme.checked = !!etat.reglages.youtube_programme;
  }
}

function rendreConnecteurs() {
  rendreQuotasOutils();
  const etats = {integre:'Intégré', integre_teste:'Intégré · testé',
    pret_a_brancher:'Prêt à brancher', guide_manuel:'Guide manuel',
    non_eligible:'Non éligible'};
  $('#connecteurs').innerHTML = (etat.connecteurs || []).map((c) => `
    <article class="connecteur-card">
      <div class="connecteur-tete"><h3>${esc(c.nom)}</h3>
      <span class="badge ${c.configure ? 'publie' : ''}">${c.configure ? 'Configuré' : esc(etats[c.etat] || c.etat)}</span></div>
      <p>${esc(c.apport)}</p>
      <dl><dt>Coût / limites</dt><dd>${esc(c.cout)}</dd>
      <dt>Clé / compte</dt><dd>${esc(c.cle)}</dd>
      <dt>Licence / CGU</dt><dd>${esc(c.licence)}</dd><dt>Santé</dt><dd>${esc(c.sante || '')}</dd></dl><details><summary>Guide de connexion</summary><ol>${(c.guide || []).map((g) => `<li>${esc(g)}</li>`).join('')}</ol></details>
    </article>`).join('');
  $('#calendrier').innerHTML = (etat.calendrier || []).slice(0, 8).map((c) =>
    `<li><strong>${esc(c.date)} · ${esc(c.heure)}</strong> ${c.plateforme === 'tiktok' ? 'TikTok' : 'YouTube'} — ${esc(c.statut)}</li>`).join('');
  $('#affiliation-liste').innerHTML = (etat.liens_affiliation || []).map((x) =>
    `<li><strong>${esc(x.nom)}</strong><br><small>${esc(x.url)}</small></li>`).join('')
    || '<li>Aucun lien pour le moment.</li>';
  const heures = etat.reglages.heures || {};
  const form = $('#form-heures');
  if (form && heures.tiktok) form.tiktok.value = heures.tiktok;
  if (form && heures.youtube) form.youtube.value = heures.youtube;
}

function rendre() {
  $('#autonomie-note').textContent = etat.autonomie_note;
  $('#pilote-auto').checked = !!etat.reglages.pilote_automatique;
  const pause = $('#btn-pause');
  pause.classList.toggle('actif', !!etat.reglages.pause_urgence);
  pause.textContent = etat.reglages.pause_urgence
    ? 'Lever la pause d\'urgence' : 'Pause d\'urgence';
  const etatStudio = $('#etat-studio'), detailStudio = $('#etat-studio-detail');
  if (etatStudio) etatStudio.textContent = etat.reglages.pause_urgence
    ? 'Studio en pause' : 'Studio en direct';
  if (detailStudio) detailStudio.textContent =
    'Version v' + (etat.version || '?') + ' · ' +
    (etat.reglages.pilote_automatique
      ? 'Pilote automatique activé' : 'Validation manuelle avant publication');
  rendreDiagnosticYoutube(etat.youtube_connexion);
  rendreDemarrage(); rendreClesApi(false); rendreKpiEtCourbe(); rendreDirect(); rendreConnecteurs(); rendreAgents(); rendreMonetisation(); rendreFile(); rendreGuide(); rendreCerveau(); rendreDocumentaires();
  $('#rapport').textContent = etat.rapport.texte;
  $('#prochaines').textContent = 'Prochaines exécutions automatiques : ' +
    Object.entries(etat.prochaines_executions)
      .map(([p, d]) => p + ' ' + String(d).slice(0, 16).replace('T', ' '))
      .join(' · ');
}

async function charger() {
  etat = await api('/api/etat');
  rendre();
}

async function actionVideo(action, id) {
  try {
    message('En cours…');
    await api(`/api/${action}/${id}`, {method: 'POST', body: '{}'});
    message('Fait.');
    await charger();
  } catch (e) { message(e.message); await charger(); }
}

const PRESETS_DUREE_JS = {short: 75, longue: 600, personnalisee: null};
function dureeChoisie(preset, secondes) {
  // Preset = durée du preset ; personnalisée = secondes saisies.
  // Les deux partent au serveur, qui applique la même règle.
  if (preset && PRESETS_DUREE_JS[preset]) {
    return {preset_duree: preset,
            duree_secondes: PRESETS_DUREE_JS[preset]};
  }
  return {preset_duree: 'personnalisee',
          duree_secondes: Number(secondes || 500)};
}
function resumeCible(zoneId, preset, secondes) {
  const zone = document.getElementById(zoneId);
  if (!zone) return;
  const choix = dureeChoisie(preset, secondes);
  const mots = Math.round(choix.duree_secondes * 145 / 60);
  zone.textContent = '🎯 Cible : ' + choix.duree_secondes + ' s ≈ ' +
    mots + ' mots de narration (débit voix mesuré, tolérance ±10 % ' +
    'ou refus honnête). Sujet ci-dessus verrouillé partout.';
}
function brancherResume(presetId, dureeId, zoneId) {
  const maj = () => resumeCible(zoneId,
    (document.getElementById(presetId) || {}).value,
    (document.getElementById(dureeId) || {}).value);
  ['change', 'input'].forEach((ev) => {
    const p = document.getElementById(presetId);
    const d = document.getElementById(dureeId);
    if (p) p.addEventListener(ev, maj);
    if (d) d.addEventListener(ev, maj);
  });
  maj();
}
brancherResume('cycle-preset', 'cycle-duree', 'cycle-cible-resume');
brancherResume('docu-preset', 'docu-duree', 'docu-cible-resume');

async function cycle(plateforme) {
  try {
    const sujet = ($('#cycle-sujet') || {}).value || '';
    const choixDuree = dureeChoisie(
      ($('#cycle-preset') || {}).value,
      ($('#cycle-duree') || {}).value);
    message('Tes agents ' + plateforme + ' travaillent' +
      (sujet ? ' sur TON sujet « ' + sujet + ' »' : '') +
      ', cible ' + choixDuree.duree_secondes + ' s : recherche ' +
      'sourcée, script dimensionné, plans mixtes, voix…');
    const corps = {
      sujet: sujet,
      duree_secondes: choixDuree.duree_secondes,
      preset_duree: choixDuree.preset_duree,
      format_video: ($('#cycle-format') || {}).value || 'vertical',
      style_cinema: ($('#cycle-style') || {}).value || 'documentaire',
      mode_film: !!(($('#cycle-mode-film') || {}).checked)};
    const r = await api('/api/cycle/' + plateforme,
                        {method: 'POST', body: JSON.stringify(corps)});
    message(r.message || ('Cycle terminé : ' + (r.statut || '')));
    await charger();
  } catch (e) {
    message(e.message);
    // v6.19 : matière insuffisante = alternatives en un clic
    // (durée atteignable, sujets voisins documentés), pas un refus sec.
    const zone = $('#cycle-cible-resume');
    if (zone && e.suggestions && e.suggestions.length) {
      zone.innerHTML = e.suggestions.map((sg, i) =>
        '<button type="button" class="btn btn-secondaire" ' +
        'data-suggestion="' + i + '">' + esc(sg.label) +
        '</button>').join(' ');
      zone.querySelectorAll('[data-suggestion]').forEach((b) => {
        b.addEventListener('click', () => {
          const sg = e.suggestions[Number(b.dataset.suggestion)];
          const champSujet = $('#cycle-sujet');
          const champDuree = $('#cycle-duree');
          const preset = $('#cycle-preset');
          if (champSujet && sg.sujet) champSujet.value = sg.sujet;
          if (champDuree && sg.duree_secondes) {
            champDuree.value = sg.duree_secondes;
          }
          if (preset) preset.value = 'personnalisee';
          cycle(plateforme);
        });
      });
    }
  }
}

$('#btn-cycle-tiktok').addEventListener('click', () => cycle('tiktok'));
$('#btn-cycle-youtube').addEventListener('click', () => cycle('youtube'));
$('#btn-rafraichir').addEventListener('click', async () => {
  try {
    const r = await api('/api/rafraichir-vues', {method: 'POST', body: '{}'});
    message('Vues rafraîchies à ' + String(r.maj_le).slice(11, 19) +
            (r.notes.length ? ' — ' + r.notes.join(' ') : ''));
    await charger();
  } catch (e) { message(e.message); }
});
$('#btn-pause').addEventListener('click', async () => {
  const actif = !(etat && etat.reglages.pause_urgence);
  await api('/api/pause', {method: 'POST',
            body: JSON.stringify({actif})});
  message(actif ? 'Pause d\'urgence active : aucune publication.'
                : 'Pause levée.');
  await charger();
});
$('#pilote-auto').addEventListener('change', async (e) => {
  const actif = e.target.checked;
  if (actif && !confirm('Activer le pilote automatique ? Tes agents ' +
      'publieront chaque jour sans validation préalable, sur tes comptes ' +
      'connectés. Tu peux couper à tout moment avec la pause d\'urgence.')) {
    e.target.checked = false; return;
  }
  try {
    await api('/api/pilote-automatique', {method: 'POST',
              body: JSON.stringify({actif, confirmation: actif})});
    message(actif ? 'Pilote automatique activé.' : 'Pilote automatique désactivé.');
    await charger();
  } catch (err) { message(err.message); e.target.checked = !actif; }
});
$('#form-metriques').addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const corps = {plateforme: f.get('plateforme'),
    abonnes: Number(f.get('abonnes')),
    vues_30_jours: Number(f.get('vues_30_jours')),
    revenus: f.get('revenus') === '' ? null : Number(f.get('revenus'))};
  try {
    await api('/api/metriques', {method: 'POST',
              body: JSON.stringify(corps)});
    message('Chiffres enregistrés (saisie manuelle étiquetée).');
    await charger();
  } catch (err) { message(err.message); }
});

/* En direct : SSE existant + rafraîchissement périodique des vues. */
try {
  const flux = new EventSource('/api/events');
  flux.onopen = () => { $('#live-dot').style.background = '#4ade80'; };
  flux.onmessage = (e) => {
    try {
      const d = JSON.parse(e.data);
      if (d.type === 'contenu') charger().catch(() => {});
    } catch (_) {}
  };
  flux.onerror = () => { $('#live-dot').style.background = '#fbbf24'; };
} catch (_) {}
setInterval(() => { charger().catch(() => {}); }, 30000);
charger().catch((e) => message(e.message));

brancherImportYoutube(document);
brancherImportOauth();
const formOauth = document.getElementById('form-oauth');
if (formOauth) formOauth.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const zone = document.getElementById('oauth-message');
  try {
    // v6.10 : sans code, TikTok ouvre l'écran officiel (callback local).
    if (!String(f.get('code') || '').trim()) {
      if (f.get('plateforme') !== 'tiktok') throw new Error(
        'Pour YouTube, utilise le bouton « Autoriser ma chaîne » ci-dessus.');
      if (String(f.get('client_id') || '').trim()) {
        await api('/api/tiktok/identifiants', {method: 'POST',
          body: JSON.stringify({environnement: 'sandbox',
            client_key: f.get('client_id'),
            client_secret: f.get('client_secret')})});
      }
      const auth = await api('/api/tiktok/autorisation?environnement=sandbox');
      if (zone) zone.textContent = auth.message ||
        'Écran TikTok officiel ouvert : autorise ton compte.';
      message('Écran TikTok officiel ouvert : autorise ton compte.');
      window.open(auth.url, '_blank', 'noopener');
      e.target.reset();
      return;
    }
    const r = await api('/api/oauth/echanger', {method: 'POST',
      body: JSON.stringify({plateforme: f.get('plateforme'),
        code: f.get('code'),
        redirect_uri: f.get('plateforme') === 'youtube'
          ? '' : f.get('redirect_uri'),
        client_id: f.get('client_id'),
        client_secret: f.get('client_secret')})});
    e.target.reset();
    if (zone) zone.textContent = r.note || 'Compte connecté durablement.';
    message('Compte connecté durablement : renouvellement automatique actif.');
    await charger();
  } catch (err) { if (zone) zone.textContent = err.message; message(err.message); }
});
const formJeton = document.getElementById('form-jeton');
if (formJeton) formJeton.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api('/api/jeton', {method: 'POST', body: JSON.stringify(
      {plateforme: f.get('plateforme'), jeton: f.get('jeton')})});
    e.target.reset();
    message('Compte connecté : jeton enregistré dans le coffre local.');
    await charger();
  } catch (err) { message(err.message); }
});


for (const [id, chemin, construire] of [
  ['form-heures', '/api/heures', (f) => ({tiktok: f.get('tiktok'), youtube: f.get('youtube')})],
  ['form-affiliation', '/api/affiliation', (f) => ({nom: f.get('nom'), url: f.get('url')})],
]) {
  const form = document.getElementById(id);
  if (form) form.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api(chemin, {method: 'POST',
        body: JSON.stringify(construire(new FormData(e.target)))});
      message('Enregistré.');
      await charger();
    } catch (err) { message(err.message); }
  });
}
const formMedias = document.getElementById('form-medias');
if (formMedias) formMedias.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const zone = $('#medias-resultats');
  zone.innerHTML = '<p class="note">Recherche en cours…</p>';
  try {
    const r = await api('/api/medias', {method: 'POST', body: JSON.stringify(
      {requete: f.get('requete'), type_media: f.get('type_media')})});
    zone.innerHTML = (r.resultats || []).map((x) =>
      `<p><strong>${esc(x.source)}</strong> · ${esc(x.titre || '')}<br>
       <small>Licence : ${esc(x.licence || 'à vérifier')} · ${esc(x.attribution || '')}</small><br>
       ${x.page ? `<a href="${esc(x.page)}" target="_blank" rel="noopener">Page source</a>` : ''}</p>`).join('')
      + (r.notes || []).map((n) => `<p class="note">${esc(n)}</p>`).join('')
      + `<p class="note">${esc(r.regle || '')}</p>`;
  } catch (err) { zone.innerHTML = '<p class="note">' + esc(err.message) + '</p>'; }
});

function rendreCerveau() {
  const c = etat.cerveau || {};
  const dec = (c.decisions || [])[0];
  const choix = dec ? Object.entries(dec.plan || {}) : [];
  const el = $('#cerveau-decisions');
  if (el) el.innerHTML = choix.length ? choix.map(([p, x]) =>
    `<article class="connecteur-card"><div class="connecteur-tete"><h3>${p === 'tiktok' ? 'TikTok' : 'YouTube'} · ${esc(x.sujet)}</h3><span class="badge publie">score ${esc(x.score_total)}</span></div><p>${esc(x.pourquoi)}</p></article>`).join('')
    : '<p class="note">Aucune décision encore : clique « Planifier la journée », le cerveau notera les sujets et expliquera ses choix ici.</p>';
  const app = c.apprentissage || {};
  const el2 = $('#cerveau-apprentissage');
  if (el2) el2.innerHTML = `<p class="note">Apprentissage : ${app.observations || 0} résultat(s) réel(s) analysé(s). ${esc(app.note || '')}</p>` +
    ((app.meilleures_niches || []).length ? '<ul class="calendrier">' + app.meilleures_niches.map((n) =>
      `<li><strong>${esc(n.cle)}</strong> score moyen ${esc(n.score_moyen)} · ${esc(n.n)} vidéo(s) · ${esc(n.vues_totales)} vues</li>`).join('') + '</ul>' : '');
}
const btnPlan = $('#btn-plan-journee');
if (btnPlan) btnPlan.addEventListener('click', async () => {
  message('Le cerveau planifie la journée…');
  try { await api('/api/plan-journee', {method: 'POST'}); await charger(); message('Journée planifiée : décisions expliquées ci-dessus.'); }
  catch (e) { message(e.message); }
});

const formMode = $('#form-mode-publication');
if (formMode) formMode.addEventListener('submit', async (e) => {
  e.preventDefault();
  const d = new FormData(formMode);
  try {
    await api('/api/mode-publication', {method: 'POST', body: JSON.stringify({
      tiktok_mode: d.get('tiktok_mode'),
      tiktok_audit_ok: !!d.get('tiktok_audit_ok'),
      youtube_programme: !!d.get('youtube_programme')})});
    await charger(); message('Mode de publication enregistré.');
  } catch (e) { message(e.message); }
});


function rendreDocumentaires() {
  const zone = document.getElementById('documentaires');
  if (!zone) return;
  const projets = etat.documentaires || [];
  if (!projets.length) {
    zone.innerHTML = '<div class="etat-vide"><strong>Aucun documentaire pour le moment</strong>' +
      'Donne une idée ci-dessus : le studio recherche les faits, écrit le script, ' +
      'trouve des photos d\'archives libres et produit le film. Il arrivera en file de validation.</div>';
    return;
  }
  zone.innerHTML = projets.map((p) => `
    <article class="video-card docu-card">
      <div class="video-miniature">
        ${p.video ? `<video controls preload="metadata" src="/api/video/${esc(p.item_id || '')}"></video>` : ''}
      </div>
      <div class="video-corps">
        <h3>${esc(p.script.titre)}</h3>
        <div class="badges">
          <span class="badge ${p.statut === 'en_validation' ? 'attente' : ''}">${esc(p.statut)}</span>
          <span class="badge">🎯 cible ${esc(p.duree_cible_secondes || Math.round((p.duree_min || 0) * 60))} s · ${esc(p.format)}</span>
          ${p.sujet_verrouille ? `<span class="badge">🔒 ${esc(p.sujet_verrouille)}</span>` : ''}
          ${(p.style_cinema || (p.script && p.script.style_cinema)) ? `<span class="badge">🎬 ${esc(p.style_cinema || p.script.style_cinema)}${p.mode_film ? ' · mode film' : ''}</span>` : ''}
          <span class="badge">${esc(p.script.scenes.length)} scènes</span>
          <span class="badge">${esc((p.photos || []).length)} photos libres</span>
          ${p.video && p.video.qc ? `<span class="badge">${esc(Math.round(p.video.qc.duree_reelle || p.video.qc.duree_secondes))} s réelles${p.video.qc.duree_ecart_pct !== null && p.video.qc.duree_ecart_pct !== undefined ? ' · écart ' + esc(p.video.qc.duree_ecart_pct) + ' %' : ''} · ${esc(p.video.qc.format)}</span>` : ''}
        </div>
        <p class="video-accroche">${esc(p.note_photos || '')}</p>
        ${p.erreur_production ? `<p class="erreur-production" role="alert">
          <strong>Production échouée :</strong> ${esc(p.erreur_production.message)}
          <br>Le film n'a pas été présenté comme prêt. Réessaie avec le
          bouton ci-dessous.</p>
          ${detailTechnique(p.erreur_production)}` : ''}
        ${p.video && p.video.qc ? `<p class="note">Contrôle qualité :
          piste vidéo ${p.video.qc.piste_video ? 'oui' : 'non'} ·
          image visible ${p.video.qc.image_visible ? 'oui' : 'non'}${ligneVolumeQc(p.video.qc)} ·
          ${esc(p.video.qc.format || '')}</p>` : ''}
        <p class="note">Sources : ${(p.script.sources || []).map((x) =>
          `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.titre)}</a>`).join(' · ')}</p>
        <form class="formulaire docu-modif" data-docu-modif="${esc(p.id)}">
          <label>Modifier en langage naturel
            <input name="demande" placeholder="raccourcis l'intro · change la photo de la scène 3 · voix plus grave" required></label>
          <button class="btn btn-secondaire" type="submit">Appliquer la modification</button>
          ${p.statut === 'a_reproduire' || p.statut === 'echec' || p.erreur_production || !p.video || !qcOk(p)
            ? `<button class="btn btn-principal" type="button" data-docu-produire="${esc(p.id)}">${p.erreur_production ? 'Réessayer la production' : 'Reproduire le film'}</button>` : ''}
        </form>
        ${(p.modifications || []).slice(-2).map((m) =>
          `<p class="note">« ${esc(m.demande)} » → ${esc((m.actions || []).join(' ; '))}</p>`).join('')}
      </div>
    </article>`).join('');
  zone.querySelectorAll('[data-docu-modif]').forEach((form) =>
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const demande = new FormData(form).get('demande');
      try {
        const r = await api(`/api/documentaire/${form.dataset.docuModif}/modifier`,
          {method: 'POST', body: JSON.stringify({demande})});
        message('Modification : ' + r.actions.join(' ; '));
        await charger();
      } catch (err) { message(err.message); }
    }));
  zone.querySelectorAll('[data-docu-produire]').forEach((b) =>
    b.addEventListener('click', async () => {
      message('Rendu du documentaire en cours : voix, caméra, habillage…');
      try {
        await api(`/api/documentaire/${b.dataset.docuProduire}/produire`,
          {method: 'POST', body: '{}'});
        message('Documentaire produit : il est en file de validation.');
        await charger();
      } catch (err) { message(err.message); await charger(); }
    }));
}
const formDocu = document.getElementById('form-documentaire');
async function lancerDocumentaire(programmer) {
  const f = new FormData(formDocu);
  const choixDuree = dureeChoisie(f.get('preset_duree'),
                                  f.get('duree_secondes'));
  const corps = {idee: programmer ? '' : f.get('idee'),
    duree_min: choixDuree.duree_secondes / 60,
    duree_secondes: choixDuree.duree_secondes,
    preset_duree: choixDuree.preset_duree,
    format_video: f.get('format_video'),
    ton: f.get('ton'), plateforme: f.get('plateforme'), produire: true,
    style_cinema: f.get('style_cinema') || 'documentaire',
    mode_film: !!f.get('mode_film')};
  message('Documentaire en production : recherche sourcée, script, archives, rendu…');
  try {
    const r = await api(programmer ? '/api/documentaire/programmer'
                                   : '/api/documentaire',
      {method: 'POST', body: JSON.stringify(corps)});
    message('Documentaire prêt à valider : ' + r.projet.script.titre);
    await charger();
  } catch (err) { message(err.message); await charger(); }
}
if (formDocu) formDocu.addEventListener('submit', (e) => {
  e.preventDefault(); lancerDocumentaire(false);
});
const btnDocuProg = document.getElementById('btn-docu-programmer');
if (btnDocuProg) btnDocuProg.addEventListener('click',
  () => lancerDocumentaire(true));


/* Agent YouTube v5 : accroches, style, titres, planning, outliers. */
const formYtSujet = document.getElementById('form-yt-sujet');
if (formYtSujet) formYtSujet.addEventListener('submit', async (e) => {
  e.preventDefault();
  const sujet = new FormData(e.target).get('sujet');
  const zone = $('#yt-sujet-resultats');
  zone.innerHTML = '<p class="note">Notation en cours…</p>';
  try {
    const a = await api('/api/youtube/accroches', {method: 'POST',
      body: JSON.stringify({sujet})});
    const t = await api('/api/youtube/titres', {method: 'POST',
      body: JSON.stringify({sujet})});
    zone.innerHTML = '<h4>5 accroches notées</h4>' + a.accroches.map((x) =>
      `<p><strong>${esc(x.score)}/100</strong> · ${esc(x.texte)}<br><small>${esc(x.raisons.join(' · '))}</small></p>`).join('')
      + '<h4>3 meilleurs titres sur 10</h4>' + t.meilleurs.map((x) =>
      `<p><strong>${esc(x.score)}/100</strong> · ${esc(x.titre)}<br><small>${esc(x.raisons.join(' · '))}</small></p>`).join('')
      + `<h4>Miniature complémentaire</h4><p><strong>${esc(t.miniature.texte)}</strong><br><small>${esc(t.miniature.concept)}</small></p>`;
  } catch (err) { zone.innerHTML = '<p class="note">' + esc(err.message) + '</p>'; }
});
const formYtStyle = document.getElementById('form-yt-style');
if (formYtStyle) formYtStyle.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const zone = $('#yt-style-resultat');
  try {
    const r = await api('/api/youtube/style', {method: 'POST',
      body: JSON.stringify({transcriptions: [f.get('t1'), f.get('t2'), f.get('t3')].filter(Boolean)})});
    const p = r.profil;
    zone.innerHTML = `<p><strong>${esc(p.videos_analysees)} vidéo(s) analysée(s)</strong><br>` +
      `<small>${esc(p.mots_par_phrase_moyen)} mots par phrase · ${esc(p.phrases_courtes_pct)} % de phrases courtes · ` +
      `expressions : ${esc((p.expressions || []).join(' · ') || 'aucune récurrente')}</small></p>` +
      `<p class="note">${esc(p.note)}. Les prochains scripts écriront dans ce style.</p>`;
    await charger();
  } catch (err) { zone.innerHTML = '<p class="note">' + esc(err.message) + '</p>'; }
});
const formYtPlan = document.getElementById('form-yt-plan');
if (formYtPlan) formYtPlan.addEventListener('submit', async (e) => {
  e.preventDefault();
  const zone = $('#yt-plan-resultat');
  try {
    const r = await api('/api/youtube/plan', {method: 'POST',
      body: JSON.stringify({heures: Number(new FormData(e.target).get('heures'))})});
    zone.innerHTML = r.plan.map((x) =>
      `<p><strong>${esc(x.jour)} ${esc(x.date)}</strong> · ${esc(x.type)} · ${esc(x.heures_wallas)} h de toi<br><small>${esc(x.sujet)}</small></p>`).join('')
      + `<p class="note">${esc(r.note)}</p>`;
  } catch (err) { zone.innerHTML = '<p class="note">' + esc(err.message) + '</p>'; }
});
const formYtOutliers = document.getElementById('form-yt-outliers');
if (formYtOutliers) formYtOutliers.addEventListener('submit', async (e) => {
  e.preventDefault();
  const zone = $('#yt-outliers-resultat');
  zone.innerHTML = '<p class="note">Analyse de la niche via l\'API officielle…</p>';
  try {
    const r = await api('/api/youtube/outliers', {method: 'POST',
      body: JSON.stringify({niche: new FormData(e.target).get('niche'), nombre: 25})});
    zone.innerHTML = (r.outliers || []).map((v) =>
      `<p><strong>×${esc(v.multiple ?? v.vues_par_abonne)}</strong> · ` +
      `<a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.titre)}</a><br>` +
      `<small>${esc(v.chaine)} · ${fmt(v.vues)} vues · médiane chaîne ${fmt(v.mediane_chaine)} · ${fmt(v.abonnes)} abonnés</small></p>`).join('')
      + ((r.analyse || {}).points_communs || []).map((x) =>
        `<p class="note">Point commun : ${esc(x)}</p>`).join('')
      + `<p class="note">${esc(r.note || '')} Quota utilisé : ${esc(r.quota_unites)} unités.</p>`;
    await charger();
  } catch (err) { zone.innerHTML = '<p class="note">' + esc(err.message) + '</p>'; }
});

const btnTestProd = document.getElementById('btn-test-production');
if (btnTestProd) btnTestProd.addEventListener('click', async () => {
  const zone = document.getElementById('test-production-resultat');
  btnTestProd.disabled = true;
  if (zone) zone.textContent = 'Test en cours : image, voix et contrôle qualité…';
  try {
    const r = await api('/api/test-production', {method: 'POST', body: '{}'});
    const caps = r.capacites || {};
    if (zone) zone.innerHTML =
      '<strong>' + esc(r.message) + '</strong><br>' +
      'ffmpeg : ' + esc(caps.ffmpeg || '') + ' · ' + esc(caps.version || '') + '<br>' +
      'Codec retenu : ' + esc(r.codec || '') +
      ' · libx264 ' + (caps.libx264 ? 'oui' : 'non') +
      ' · zoompan ' + (caps.zoompan ? 'oui' : 'non') +
      ' · sous-titres ' + (caps.subtitles ? 'oui' : 'non') + '<br>' +
      'Contrôle qualité : piste vidéo ' + (r.qc && r.qc.piste_video ? 'oui' : 'non') +
      ' · image visible ' + (r.qc && r.qc.image_visible ? 'oui' : 'non') +
      ' · voix ' + esc((r.voix && r.voix.moteur) || '') +
      (r.detail_technique ? detailTechnique(r) : '');
    message(r.message);
  } catch (err) {
    if (zone) zone.textContent = err.message;
    message(err.message);
  } finally { btnTestProd.disabled = false; }
});

/* STUDIO-IA v6 : centre de commande, usine, finances — tout est relié. */
let centre = null;
function carteCentre(titre, valeur, detail) {
  return `<article class="agent-card"><h3>${esc(titre)}</h3>
    <strong class="centre-valeur">${esc(String(valeur))}</strong>
    <p>${esc(detail || '')}</p></article>`;
}
function rendreCentre() {
  if (!centre) return;
  const p = centre.projets_en_cours || {};
  const f = centre.finances || {};
  $('#centre-resume').innerHTML = [
    carteCentre('Vidéos en validation', p.videos_en_validation || 0,
      'En attente de ton feu vert, QC passé uniquement.'),
    carteCentre('Prêtes à publier', p.videos_pretes || 0,
      'Visuels réels licenciés et image prouvée.'),
    carteCentre('Publiées', p.videos_publiees || 0,
      fmt((centre.statistiques || {}).vues_publiees || 0) + ' vues réelles.'),
    carteCentre('Articles', p.articles || 0, 'SEO sourcés, images libres.'),
    carteCentre('Documentaires', p.documentaires || 0, 'Durée libre.'),
    carteCentre('Campagnes actives', p.campagnes_actives || 0,
      (centre.publications_programmees || []).map((x) =>
        x.plateforme + ' ' + (x.heure || '')).join(' · ')),
  ].join('');
  $('#agents12').innerHTML = (centre.agents12 || []).map((a) => `
    <article class="agent-card"><h3>${esc(a.nom)}</h3>
      <p>${esc(a.role)}</p>
      <p class="note">État : ${esc(a.etape || 'en attente')} ·
        ${fmt(a.executions_total || 0)} exécutions journalisées</p>
      ${(a.executions || []).map((e) => `<p class="note">${e.ok ? '✓' : '✗'}
        ${esc(e.action)} — ${esc(e.resultat)}</p>`).join('')}
    </article>`).join('');
  $('#centre-alertes').innerHTML = (centre.alertes || []).length
    ? centre.alertes.map((a) => `<li>${esc(a.message)}</li>`).join('')
    : '<li>Aucune alerte : tout est cohérent.</li>';
  $('#centre-historique').innerHTML =
    (centre.executions_agents || []).slice(0, 20).map((e) =>
      `<li>${esc(String(e.date).slice(0, 19).replace('T', ' '))} ·
       ${esc(e.agent)} · ${esc(e.action)} — ${esc(e.resultat)}</li>`).join('')
    || '<li>Historique vide pour le moment.</li>';
  $('#bibliotheque-medias').innerHTML =
    (centre.bibliotheque_medias || []).length
    ? centre.bibliotheque_medias.slice(0, 30).map((m) =>
      `<p>${esc(m.type || '')} · ${esc(m.source || '')} ·
       ${esc(m.attribution || '')} · ${esc(m.licence || '')}</p>`).join('')
    : '<p class="note">Aucun visuel licencié journalisé pour le moment. ' +
      'Chaque production v6 y ajoutera ses crédits.</p>';
  $('#finances-resume').innerHTML = [
    carteCentre('Chiffre d’affaires réel', fmt(f.chiffre_affaires || 0) + ' €',
      'Montants encaissés uniquement.'),
    carteCentre('Dépenses', fmt(f.depenses || 0) + ' €', 'Saisies réelles.'),
    carteCentre('Bénéfice net', fmt(f.benefice_net || 0) + ' €',
      f.roi_pct === null || f.roi_pct === undefined ? 'ROI : dépenses à saisir.'
        : 'ROI ' + fmt(f.roi_pct) + ' %'),
    carteCentre('Revenu / 1000 vues',
      f.revenu_pour_1000_vues === null || f.revenu_pour_1000_vues === undefined
        ? '—' : fmt(f.revenu_pour_1000_vues) + ' €',
      'Calculé sur vues publiées réelles.'),
  ].join('');
  const groupes = [['Par source', f.par_source], ['Par plateforme', f.par_plateforme],
                   ['Par niche', f.par_niche], ['Par contenu', f.par_contenu]];
  $('#finances-detail').innerHTML = groupes.map(([titre, g]) =>
    `<h3>${esc(titre)}</h3>` + (g && Object.keys(g).length
      ? Object.entries(g).map(([nom, v]) =>
        `<p>${esc(nom)} : revenus ${fmt(v.revenus)} € · dépenses ` +
        `${fmt(v.depenses)} € · bénéfice ${fmt(v.benefice)} €</p>`).join('')
      : '<p class="note">Aucun montant réel pour le moment.</p>')).join('')
    + `<p class="note">${esc(f.note || '')}</p>`;
  const canvas = $('#courbe-finances');
  if (canvas && canvas.getContext) {
    const ctx = canvas.getContext('2d');
    const tx = (f.transactions || []).slice().reverse();
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = '#19f2e6'; ctx.lineWidth = 3; ctx.beginPath();
    let cumul = 0; const points = tx.map((t) => {
      cumul += t.type === 'revenu' ? t.montant : -t.montant; return cumul; });
    if (points.length) {
      const max = Math.max(...points.map(Math.abs), 1);
      points.forEach((v, i) => {
        const x = 30 + i * (canvas.width - 60) / Math.max(1, points.length - 1);
        const y = canvas.height / 2 - v / max * (canvas.height / 2 - 20);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
    } else {
      ctx.fillStyle = '#cfc9ff'; ctx.font = '24px sans-serif';
      ctx.fillText('Aucune transaction réelle : courbe vide, pas simulée.', 30, 110);
    }
  }
  $('#campagnes-liste').innerHTML = (centre.campagnes || []).length
    ? centre.campagnes.map((c) => `<p><strong>${esc(c.nom)}</strong> ·
        ${esc(c.cadence)} · ${esc((c.plateformes || []).join(', '))} ·
        ${esc(c.statut)}
        <button class="btn btn-discret" data-campagne="${esc(c.id)}">Lancer</button></p>`).join('')
    : '<p class="note">Aucune campagne créée pour le moment.</p>';
  document.querySelectorAll('[data-campagne]').forEach((b) =>
    b.addEventListener('click', async () => {
      try { message('Campagne en cours…');
        await api('/api/campagnes/' + b.dataset.campagne + '/lancer',
                  {method: 'POST', body: '{}'});
        message('Campagne terminée : contenus en validation.');
        await charger(); await chargerCentre();
      } catch (e) { message(e.message); }
    }));
}
async function chargerCentre() {
  try { centre = await api('/api/centre-commande'); rendreCentre(); }
  catch (e) { message(e.message); }
}
const btnCentre = document.getElementById('btn-centre');
if (btnCentre) btnCentre.addEventListener('click', chargerCentre);
const formRecherche = document.getElementById('form-recherche');
if (formRecherche) formRecherche.addEventListener('submit', async (e) => {
  e.preventDefault();
  try { message('TREND HUNTER et NICHE HUNTER travaillent…');
    const r = await api('/api/recherche-automatique',
                        {method: 'POST', body: '{}'});
    $('#recherche-resultats').innerHTML = (r.candidats || []).slice(0, 10)
      .map((c) => `<p><strong>${esc(c.sujet)}</strong> · score ${fmt(c.score)} ·
        niche ${esc(c.niche)} · potentiel commercial
        ${esc(c.potentiel_commercial.niveau)} (${fmt(c.potentiel_commercial.score)})<br>
        <small>${esc(c.pourquoi)} · mots-clés : ${esc((c.mots_cles || []).join(', '))}</small></p>`)
      .join('') || '<p class="note">Aucun candidat exploitable.</p>';
    message('Recherche terminée : idées du jour préparées.');
    await chargerCentre();
  } catch (err) { message(err.message); }
});
const formArticle = document.getElementById('form-article');
if (formArticle) formArticle.addEventListener('submit', async (e) => {
  e.preventDefault();
  const sujet = new FormData(e.target).get('sujet');
  try { message('RÉDACTEUR et VÉRIFICATEUR travaillent…');
    const a = await api('/api/article', {method: 'POST',
      body: JSON.stringify({sujet})});
    $('#article-resultat').innerHTML =
      `<p><strong>${esc(a.titre)}</strong></p><p>${esc(a.intro)}</p>
       <p class="note">${fmt(a.verification.faits_sources)} faits sourcés ·
       ${fmt(a.verification.images_licenciees)} images licenciées ·
       export HTML/Markdown prêt.</p>
       <button class="btn btn-discret" id="btn-publier-article">Publier sur mon site WordPress / exporter</button>`;
    const b = document.getElementById('btn-publier-article');
    if (b) b.addEventListener('click', async () => {
      try { const r = await api('/api/article/' + a.id + '/publier-site',
          {method: 'POST', body: JSON.stringify({site_url: ''})});
        message((r.publication || {}).note || 'Article exporté.');
      } catch (err) { message(err.message); }
    });
    await chargerCentre();
  } catch (err) { message(err.message); }
});
const formCampagne = document.getElementById('form-campagne');
if (formCampagne) formCampagne.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try { await api('/api/campagnes', {method: 'POST', body: JSON.stringify({
      nom: f.get('nom'), cadence: f.get('cadence'),
      plateformes: String(f.get('plateformes')).split(',').map((x) => x.trim()),
      style_cinema: f.get('style_cinema') || 'documentaire',
      mode_film: !!f.get('mode_film'),
      ...dureeChoisie(f.get('preset_duree'), f.get('duree_secondes'))})});
    message('Campagne créée.'); await chargerCentre();
  } catch (err) { message(err.message); }
});
const formMoteur = document.getElementById('form-moteur-video');
if (formMoteur) formMoteur.addEventListener('submit', async (e) => {
  e.preventDefault();
  try { const r = await api('/api/moteur-video', {method: 'POST',
      body: JSON.stringify({moteur: new FormData(e.target).get('moteur')})});
    message('Moteur vidéo : ' + r.moteur_video);
  } catch (err) { message(err.message); }
});
const btnOutils = document.getElementById('btn-outils-locaux');
if (btnOutils) btnOutils.addEventListener('click', async () => {
  try { const r = await api('/api/outils-locaux');
    $('#outils-locaux-resultat').innerHTML = Object.entries(r)
      .filter(([k]) => k !== 'note')
      .map(([k, v]) => `<p>${esc(k)} : ${v.present ? 'présent' : 'absent'} ` +
        `${esc(v.url || v.chemin || '')}</p>`).join('')
      + `<p class="note">${esc(r.note || '')}</p>`;
  } catch (err) { message(err.message); }
});
const formTransaction = document.getElementById('form-transaction');
if (formTransaction) formTransaction.addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try { await api('/api/finances', {method: 'POST', body: JSON.stringify({
      type: f.get('type'), montant: Number(f.get('montant')),
      source: f.get('source'), plateforme: f.get('plateforme'),
      niche: f.get('niche'), contenu: f.get('contenu')})});
    message('Montant réel enregistré.'); await chargerCentre();
  } catch (err) { message(err.message); }
});
chargerCentre();

// ——— v6.3 : voix réaliste, progression + repli automatique ———
let suiviVoix = null;
async function chargerVoix() {
  const zone = document.getElementById('voix-liste');
  if (!zone) return;
  try {
    const r = await api('/api/voix');
    const inst = r.installation || {};
    const agnesNote = document.getElementById('agnes-note');
    if (agnesNote && r.agnes) {
      agnesNote.textContent = '🎬 Plans générés Agnes : ' +
        (r.agnes.cle_presente
          ? 'clé collée, plans forts/reconstitutions actifs (' +
            r.agnes.plans_en_cache + ' en cache). '
          : 'aucune clé collée — colle-la dans 🔑 Mes clés API, ' +
            'carte Agnes, pour activer les plans générés. ') +
        r.agnes.note_promo;
    }
    const msg = document.getElementById('voix-message');
    if (msg) {
      const progression = Math.max(0, Math.min(100,
        Number(inst.progression || 0)));
      msg.innerHTML = `
        <div class="voix-progression" role="status">
          <strong>${inst.en_cours ? 'Installation automatique en cours'
            : inst.termine ? 'Voix prête'
            : inst.erreur ? 'Installation à réparer' : 'Voix'}</strong>
          <p>${esc(inst.message || 'Choisis une voix ci-dessous.')}</p>
          ${inst.etape ? `<p class="note">${esc(inst.etape)}</p>` : ''}
          ${(inst.en_cours || progression) ? `
            <div class="barre" aria-label="Progression ${progression} %">
              <div style="width:${progression}%"></div></div>
            <p class="note">${progression} %${inst.octets_total
              ? ' · ' + Math.round(inst.octets_recus / 1048576) + ' / ' +
                Math.round(inst.octets_total / 1048576) + ' Mo' : ''}</p>` : ''}
          ${inst.detail_technique ? `<details class="detail-technique">
            <summary>Détail technique exact (copier et envoyer à Bulle)</summary>
            <pre>${esc(inst.detail_technique)}</pre></details>` : ''}
        </div>`;
    }
    zone.innerHTML = (r.voix || []).map((v) => `
      <article class="connecteur-card">
        <div class="connecteur-tete"><h3>${esc(v.nom)}</h3>
        <span class="badge">${v.choisie ? 'choisie' : (v.installee ? 'installée' : 'à installer')}</span></div>
        <p>${esc(v.note)}</p>
        <p class="note">${esc(v.licence)} · ~${esc(v.taille_mo)} Mo, une fois</p>
        ${v.probleme ? `<p class="note">${esc(v.probleme)}</p>` : ''}
        <div class="actions">
          ${v.installee
            ? `<button class="btn btn-secondaire" data-voix-apercu="${esc(v.id)}">Écouter l'aperçu</button>
               <button class="btn btn-principal" data-voix-choisir="${esc(v.id)}">Choisir cette voix</button>`
            : `<button class="btn btn-principal" data-voix-installer="${esc(v.id)}"
                 ${inst.en_cours ? 'disabled' : ''}>
                 ${inst.en_cours ? 'Installation en cours…' :
                   (v.modele_present || inst.erreur
                     ? 'Réparer l’installation' : 'Installer (gratuit, une fois)')}</button>`}
        </div>
        <audio controls preload="none" id="apercu-${esc(v.id)}" style="width:100%;margin-top:8px"></audio>
      </article>`).join('');
    zone.querySelectorAll('[data-voix-installer]').forEach((b) =>
      b.addEventListener('click', async () => {
        try {
          b.disabled = true; b.textContent = 'Installation en cours…';
          const r2 = await api('/api/voix/installer', {method: 'POST',
            body: JSON.stringify({voix: b.dataset.voixInstaller})});
          message(r2.message || 'Installation lancée.');
          await chargerVoix();
        } catch (err) { message(err.message); await chargerVoix(); }
      }));
    zone.querySelectorAll('[data-voix-choisir]').forEach((b) =>
      b.addEventListener('click', async () => {
        try {
          const r2 = await api('/api/voix/choisir', {method: 'POST',
            body: JSON.stringify({voix: b.dataset.voixChoisir})});
          message(r2.message); await chargerVoix(); await charger();
        } catch (err) { message(err.message); }
      }));
    zone.querySelectorAll('[data-voix-apercu]').forEach((b) =>
      b.addEventListener('click', async () => {
        try {
          const rep = await fetch('/api/voix/apercu', {method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({voix: b.dataset.voixApercu})});
          if (!rep.ok) throw new Error((await rep.json()).erreur || 'Aperçu impossible');
          const url = URL.createObjectURL(await rep.blob());
          const audio = document.getElementById('apercu-' + b.dataset.voixApercu);
          audio.src = url; await audio.play();
        } catch (err) { message(err.message); }
      }));
    if (inst.en_cours && !suiviVoix) {
      suiviVoix = setInterval(async () => {
        const r3 = await api('/api/voix');
        await chargerVoix();
        if (!r3.installation.en_cours) {
          clearInterval(suiviVoix); suiviVoix = null;
          message(r3.installation.message || '');
          await charger();
        }
      }, 3000);
    }
  } catch (err) { /* page reste fonctionnelle, message global si action */ }
}
chargerVoix();

// ——— Diagnostic audio : tonalité + voix, volume mesuré, cause exacte ———
const btnTestAudio = document.getElementById('btn-test-audio');
if (btnTestAudio) btnTestAudio.addEventListener('click', async () => {
  const zone = document.getElementById('test-audio-resultat');
  const lecteur = document.getElementById('test-audio-lecteur');
  btnTestAudio.disabled = true;
  btnTestAudio.textContent = '🔊 Test audio en cours…';
  if (zone) zone.textContent = 'Rendu tonalité + voix et mesure du volume…';
  try {
    const r = await api('/api/audio/test', {method: 'POST', body: '{}'});
    const ff = r.ffmpeg || {}; const vol = r.volume || {};
    const voix = r.voix || {}; const valid = voix.validation || {};
    if (zone) zone.innerHTML =
      '<p><strong>' + esc(r.message || '') + '</strong></p>' +
      '<p class="note">ffmpeg : ' + (ff.present ? 'présent' : 'ABSENT') +
      (ff.version ? ' (' + esc(ff.version) + ')' : '') +
      ' · AAC ' + (ff.aac ? 'oui' : 'non') +
      ' · loudnorm ' + (ff.loudnorm ? 'oui' : 'non') + '<br>' +
      'Voix : ' + (voix.ok ? 'audible' : 'absente/inaudible') +
      (voix.moteur ? ' — ' + esc(voix.moteur) : '') +
      (valid.volume_moyen_db !== undefined && valid.volume_moyen_db !== null
        ? ' (WAV moyen ' + fmtDb(valid.volume_moyen_db) + ' dB, max ' +
          fmtDb(valid.volume_max_db) + ' dB)' : '') + '<br>' +
      'Fichier de test : volume moyen ' + fmtDb(vol.volume_moyen_db) +
      ' dB, max ' + fmtDb(vol.volume_max_db) + ' dB · ' +
      esc(vol.codec_audio || '?') + ' ' + esc(vol.canaux_audio || '') +
      ' ' + esc(vol.frequence_audio || '') + ' Hz · ' +
      esc(vol.duree_secondes || '?') + ' s</p>' +
      (r.detail_technique ? detailTechnique(r) : '');
    if (lecteur && r.url) {
      lecteur.src = r.url + '?t=' + Date.now();
      lecteur.load();
      try { await lecteur.play(); } catch (e) { /* clic manuel possible */ }
    }
    message(r.message || 'Test audio terminé.');
  } catch (err) {
    if (zone) zone.textContent = '❌ ' + err.message;
    message(err.message);
  } finally {
    btnTestAudio.disabled = false;
    btnTestAudio.textContent = '🔊 Tester l’audio';
  }
});

// Données du compte TikTok (profil, stats, vues récentes) :
// /api/tiktok/profil, scopes user.info.profile + user.info.stats +
// video.list. Chiffres réels uniquement : refusé/absent = « — » et
// erreur TikTok exacte affichée, avec demande de ré-autorisation.
let profilTikTok = null;
function htmlProfilTikTok(r) {
  if (!r) return '<p class="note">Profil TikTok : chargement…</p>';
  if (!r.connecte || !r.profil) {
    return `<p class="tiktok-profil-etat">${esc(r.message ||
      'Compte TikTok non connecté.')}</p>` +
      (r.erreur_exacte ? `<p class="tiktok-profil-erreur" role="alert">` +
        `${esc(r.erreur_exacte)}</p>` : '') +
      (r.note_scopes ? `<p class="note">${esc(r.note_scopes)}</p>` : '');
  }
  const p = r.profil;
  const avatar = /^https:\/\//.test(p.avatar_url || '')
    ? `<img class="tiktok-avatar" src="${esc(p.avatar_url)}" alt=""
         width="56" height="56" loading="lazy">`
    : '<span class="tiktok-avatar tiktok-avatar-vide" aria-hidden="true">♪</span>';
  const stats = [['Abonnés', p.follower_count],
                 ['Abonnements', p.following_count],
                 ["J'aime totaux", p.likes_count],
                 ['Vidéos', p.video_count]]
    .map(([nom, val]) => `<div class="tiktok-stat"><strong>${fmt(val)}</strong>` +
      `<small>${esc(nom)}</small></div>`).join('');
  const videos = (r.videos || []).length
    ? '<h4>Vues récentes</h4><ul class="tiktok-videos">' +
      r.videos.map((v) => {
        const date = v.create_time
          ? new Date(v.create_time * 1000).toLocaleDateString('fr-FR')
          : '';
        return `<li><span class="tiktok-video-titre">${esc(v.title ||
          '(sans titre)')}</span>` +
          `<span class="tiktok-video-chiffres">${fmt(v.view_count)} vues · ` +
          `${fmt(v.like_count)} j'aime · ${fmt(v.comment_count)} ` +
          `commentaires · ${fmt(v.share_count)} partages` +
          (date ? ` · ${esc(date)}` : '') + '</span></li>';
      }).join('') + '</ul>'
    : (r.videos_disponibles
        ? '<p class="note">Aucune vidéo récente renvoyée par TikTok.</p>'
        : '');
  return `<div class="tiktok-profil-tete">${avatar}<div>
      <strong>${esc(p.display_name || 'Compte TikTok')}` +
      `${p.is_verified ? ' ✓' : ''}</strong>` +
      (p.username ? `<small>@${esc(p.username)}</small>` : '') +
      (p.bio_description
        ? `<small>${esc(p.bio_description)}</small>` : '') +
    `</div></div><div class="tiktok-stats">${stats}</div>${videos}` +
    (r.message ? `<p class="note">${esc(r.message)}</p>` : '') +
    (r.erreur_exacte ? `<p class="tiktok-profil-erreur" role="alert">` +
      `${esc(r.erreur_exacte)}</p>` : '') +
    (r.videos_erreur_exacte && r.videos_erreur_exacte !== r.erreur_exacte
      ? `<p class="tiktok-profil-erreur" role="alert">Vues récentes : ` +
        `${esc(r.videos_erreur_exacte)}</p>` : '') +
    (r.reautorisation_requise && r.note_scopes
      ? `<p class="note">⚠️ ${esc(r.note_scopes)}</p>` : '') +
    (r.maj_le ? `<p class="note">Lu sur TikTok le ` +
      `${esc(String(r.maj_le).slice(0, 16).replace('T', ' '))} ` +
      `(${esc(r.environnement || '')}).</p>` : '');
}
function rendreProfilTikTok() {
  document.querySelectorAll('[data-tiktok-profil]').forEach((zone) => {
    zone.innerHTML = htmlProfilTikTok(profilTikTok);
  });
}
async function chargerProfilTikTok(annoncer) {
  const boutons = document.querySelectorAll(
    '[data-rafraichir-tiktok-profil]');
  boutons.forEach((b) => { b.disabled = true; });
  try {
    profilTikTok = await api('/api/tiktok/profil');
    rendreProfilTikTok();
    if (annoncer) message(profilTikTok.message || 'Profil TikTok lu.',
      profilTikTok.ok ? 'succes' : 'erreur');
  } catch (e) {
    profilTikTok = {connecte: false, profil: null,
      message: 'Profil TikTok illisible pour le moment.',
      erreur_exacte: e.message};
    rendreProfilTikTok();
    if (annoncer) message(e.message, 'erreur');
  } finally {
    boutons.forEach((b) => { b.disabled = false; });
  }
}
document.addEventListener('click', (ev) => {
  if (ev.target.closest &&
      ev.target.closest('[data-rafraichir-tiktok-profil]')) {
    chargerProfilTikTok(true);
  }
});

// v6.9 TikTok Sandbox : identifiants séparés + Login Kit en un clic.
async function chargerConnexionTikTok() {
  const zone = document.getElementById('tiktok-sandbox-message');
  if (!zone) return;
  try {
    const r = await api('/api/tiktok/connexion');
    zone.textContent = r.message || '';
    const form = document.getElementById('form-tiktok-sandbox');
    if (form && r.environnement) form.environnement.value = r.environnement;
  } catch (e) { zone.textContent = '⚠️ ' + e.message; }
}
const formTikTokSandbox = document.getElementById('form-tiktok-sandbox');
if (formTikTokSandbox) {
  formTikTokSandbox.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const zone = document.getElementById('tiktok-sandbox-message');
    const f = new FormData(formTikTokSandbox);
    try {
      const r = await api('/api/tiktok/identifiants', {method: 'POST',
        body: JSON.stringify({environnement: f.get('environnement'),
          client_key: f.get('client_key'),
          client_secret: f.get('client_secret')})});
      formTikTokSandbox.client_key.value = '';
      formTikTokSandbox.client_secret.value = '';
      zone.textContent = r.message || '✅ Identifiants TikTok enregistrés.';
    } catch (e) { zone.textContent = '⚠️ ' + e.message; }
  });
  const btn = formTikTokSandbox.querySelector('[data-connecter-tiktok]');
  if (btn) btn.addEventListener('click', async () => {
    const zone = document.getElementById('tiktok-sandbox-message');
    const env = formTikTokSandbox.environnement.value || 'sandbox';
    try {
      // v6.10 : clés collées mais pas encore enregistrées = on enregistre d'abord.
      if (formTikTokSandbox.client_key.value.trim()) {
        await api('/api/tiktok/identifiants', {method: 'POST',
          body: JSON.stringify({environnement: env,
            client_key: formTikTokSandbox.client_key.value,
            client_secret: formTikTokSandbox.client_secret.value})});
        formTikTokSandbox.client_key.value = '';
        formTikTokSandbox.client_secret.value = '';
      }
      const r = await api('/api/tiktok/autorisation?environnement=' +
        encodeURIComponent(env));
      zone.textContent = r.message || 'Écran TikTok officiel ouvert.';
      window.open(r.url, '_blank', 'noopener');
    } catch (e) { zone.textContent = '⚠️ ' + e.message; }
  });
  chargerConnexionTikTok();
  chargerProfilTikTok(false);
}

// Mode UGC : plan seul (prompts, sous-titres, étiquettes, coût Muse
// affiché avant) — aucune génération payante, aucune publication.
const formUgc = document.getElementById('form-ugc');
if (formUgc) {
  formUgc.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const zone = document.getElementById('ugc-resultat');
    const f = new FormData(formUgc);
    zone.textContent = 'Préparation du plan UGC…';
    try {
      const r = await api('/api/ugc/plan', {method: 'POST',
        body: JSON.stringify({
          script: f.get('script'), produit: f.get('produit'),
          sujet: f.get('produit'),
          presentateur: f.get('presentateur'),
          fournisseur: f.get('fournisseur'),
          sponsorise: formUgc.sponsorise.checked,
          marque: f.get('marque')})});
      const esc = (t) => String(t || '').replace(/[&<>"]/g,
        (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
      let html = '<p><strong>' + r.nb_prises + ' prise(s) 9:16, ~' +
        r.duree_totale_estimee_s + ' s</strong> · étiquette écran : ' +
        esc(r.etiquette_ecran) + '</p><p class="note">' +
        esc(r.note_fournisseur) + '</p>';
      (r.alertes || []).forEach((a) => {
        html += '<p class="note">⛔ ' + esc(a.message) + '</p>'; });
      (r.segments || []).forEach((s) => {
        html += '<details><summary>Prise ' + s.prise + ' (' +
          s.duree_clip_s + ' s) — « ' + esc(s.texte) + ' »</summary>' +
          '<pre style="white-space:pre-wrap">' + esc(s.prompt) +
          '</pre></details>'; });
      html += '<details><summary>Légende + checklist publication</summary>' +
        '<pre style="white-space:pre-wrap">' + esc(r.legende) + '\n\n' +
        esc(JSON.stringify(r.checklist_publication, null, 2)) +
        '</pre></details>';
      zone.innerHTML = html;
    } catch (e) { zone.textContent = '⚠️ ' + e.message; }
  });
}
