<?php
// À copier sous le nom financyou-config.php, à côté du dossier « www » de
// l'hébergement, jamais dedans, et jamais dans le dépôt : il contient des secrets.
return [
    'site_url' => 'https://exemple.fr',        // sans barre finale
    'db_dsn' => 'mysql:host=SERVEUR;dbname=BASE;charset=utf8mb4',
    'db_user' => 'UTILISATEUR',
    'db_password' => 'MOT_DE_PASSE',
    'brevo_key' => 'CLE_API',
    'brevo_list' => 0,                         // numéro de la liste d'attente
    'brevo_template' => 0,                     // numéro du modèle de confirmation
    'daily_signups' => 200,                    // Brevo gratuit : 300 e-mails par jour
];
