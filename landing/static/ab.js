// Test A/B de la page d'accueil : tirage de la version, comptage, inscription.
//
// Rien n'est enregistré dans le navigateur, ni cookie ni stockage local : un
// visiteur qui revient à l'accueil est tiré à nouveau. Sans adresse de collecte
// (data-endpoint vide), rien n'est envoyé et le formulaire le dit.
(function () {
  'use strict';

  var VARIANTS = ['a', 'b', 'c'];
  var MARK = 'tirage';

  var shown = document.documentElement.dataset.variant;
  var query = new URLSearchParams(window.location.search);

  function address(page) {
    // Les paramètres de campagne (utm_…) suivent le visiteur.
    var rest = query.toString();
    return page + (rest ? '?' + rest : '') + window.location.hash;
  }

  if (!shown) {
    query.set(MARK, '1');
    window.location.replace(
      address(VARIANTS[Math.floor(Math.random() * VARIANTS.length)] + '.html'));
    return;
  }

  // Seule une arrivée par le tirage compte. La marque est retirée de l'adresse :
  // une page rechargée ou un lien partagé montre la version, hors du test.
  var drawn = query.has(MARK);
  if (drawn) {
    query.delete(MARK);
    window.history.replaceState(null, '', address(window.location.pathname));
  }

  // Un site spécialisé n'a qu'une page : sans tirage, chaque arrivée compte.
  var counted = drawn || document.documentElement.dataset.count === 'always';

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
    if (endpoint && counted) {
      send(endpoint, { event: 'visit', variant: shown }).catch(function (error) { console.warn('Visite non comptée :', error); });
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
          event: 'signup', variant: shown, email: field.value.trim(), drawn: drawn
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
