// Test A/B de la page d'accueil : tirage de la version, comptage, inscription.
//
// Le navigateur retient seulement la version tirée et le fait que la visite a
// été comptée : ni identifiant, ni cookie. Sans adresse de collecte
// (data-endpoint vide), rien n'est envoyé et le formulaire le dit.
(function () {
  'use strict';

  var VARIANTS = ['a', 'b', 'c'];
  var VARIANT_KEY = 'financyou-page';
  var COUNTED_KEY = 'financyou-page-comptee';

  // Le stockage peut être refusé (navigation privée, réglages) : on le signale
  // par null ou false, et la visite n'entre pas dans le test.
  function read(key) {
    try { return window.localStorage.getItem(key); } catch (error) { return null; }
  }
  function write(key, value) {
    try { window.localStorage.setItem(key, value); return read(key) === value; } catch (error) { return false; }
  }

  // « ?apercu » montre une version sans tirage ni comptage.
  var preview = new URLSearchParams(window.location.search).has('apercu');
  var match = /\/([abc])(?:\.html)?$/.exec(window.location.pathname);
  var shown = match ? match[1] : '';

  var assigned = read(VARIANT_KEY);
  if (VARIANTS.indexOf(assigned) === -1) { assigned = null; }

  if (!preview && shown !== (assigned || 'aucune')) {
    // Accueil, ou lien direct vers une version : chaque visiteur passe par le
    // tirage, sinon les liens partagés favoriseraient une version.
    var target = assigned || VARIANTS[Math.floor(Math.random() * VARIANTS.length)];
    var stored = assigned !== null || write(VARIANT_KEY, target);
    if (shown !== target || !stored) {
      // Les paramètres de campagne (utm_…) suivent le visiteur.
      var query = window.location.search;
      if (!stored) { query += (query ? '&' : '?') + 'apercu'; }
      window.location.replace(target + '.html' + query + window.location.hash);
      return;
    }
  }

  function send(endpoint, payload) {
    return window.fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive: true
    }).then(function (response) {
      if (!response.ok) { throw new Error('Réponse ' + response.status); }
    });
  }

  function start() {
    var endpoint = document.body.dataset.endpoint;
    if (endpoint && !preview && read(COUNTED_KEY) === null) {
      send(endpoint, { event: 'visit', variant: shown }).then(function () {
        write(COUNTED_KEY, 'oui');
      }).catch(function (error) { console.warn('Visite non comptée :', error); });
    }

    document.querySelectorAll('form.signup').forEach(function (form) {
      // Inactif dans le HTML : sans ce script, l'adresse partirait dans l'URL.
      form.querySelector('button').disabled = false;
      form.addEventListener('submit', function (event) {
        event.preventDefault();
        var field = form.elements.email;
        var button = form.querySelector('button');
        var status = form.querySelector('.signup-status');
        if (!field.checkValidity()) {
          status.textContent = 'Saisissez une adresse complète, par exemple prenom@exemple.fr.';
          field.focus();
          return;
        }
        if (!endpoint) {
          status.textContent = 'Les inscriptions ne sont pas encore ouvertes : votre adresse n’a pas été envoyée.';
          return;
        }
        button.disabled = true;
        status.textContent = 'Envoi en cours…';
        send(endpoint, {
          event: 'signup', variant: shown, email: field.value.trim(), preview: preview
        }).then(function () {
          status.textContent = 'C’est noté. Vous recevrez un e-mail à l’ouverture.';
          form.reset();
        }).catch(function (error) {
          console.warn('Inscription non envoyée :', error);
          status.textContent = 'L’inscription n’a pas abouti. Vérifiez votre connexion et réessayez.';
        }).finally(function () { button.disabled = false; });
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else { start(); }
}());
