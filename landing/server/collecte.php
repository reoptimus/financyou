<?php
/**
 * Réception des visites et des inscriptions de la page d'accueil.
 *
 * Une visite ajoute 1 à un compteur par jour et par version : ni adresse IP, ni
 * identifiant. Une inscription est transmise à Brevo, qui envoie l'e-mail de
 * confirmation ; l'adresse n'est ni gardée ici, ni écrite dans un journal.
 *
 * Réglages : financyou-config.php, à côté du dossier du site et jamais dedans
 * (modèle : financyou-config.exemple.php).
 */

declare(strict_types=1);

// a, b, c : test de la page FinancYou ; i : site Indépendance financière.
const VARIANTS = ['a', 'b', 'c', 'i', 's', 'g'];
const MAX_BODY = 2000;

function answer(int $status, string $error = ''): never
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($error === '' ? ['ok' => true] : ['error' => $error], JSON_UNESCAPED_UNICODE);
    exit;
}

function count_event(PDO $db, string $event, string $variant): void
{
    $key = [date('Y-m-d'), $event, $variant];
    $add = $db->prepare('UPDATE landing_counts SET total = total + 1 '
        . 'WHERE day = ? AND event = ? AND variant = ?');
    $add->execute($key);
    if ($add->rowCount() > 0) {
        return;
    }
    try {
        $db->prepare('INSERT INTO landing_counts (day, event, variant, total) VALUES (?, ?, ?, 1)')
            ->execute($key);
    } catch (PDOException $error) {
        if ($error->getCode() !== '23000') {
            throw $error;
        }
        $add->execute($key); // une autre requête vient de créer la ligne
    }
}

/** Demander à Brevo l'e-mail de confirmation. Vrai si une inscription est créée. */
function request_confirmation(array $config, string $email, string $variant, bool $drawn): bool
{
    $request = curl_init($config['brevo_url'] ?? 'https://api.brevo.com/v3/contacts/doubleOptinConfirmation');
    curl_setopt_array($request, [
        CURLOPT_POST => true,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT => 10,
        CURLOPT_HTTPHEADER => ['Content-Type: application/json', 'Accept: application/json',
            'api-key: ' . $config['brevo_key']],
        CURLOPT_POSTFIELDS => json_encode([
            'email' => $email,
            'includeListIds' => [$config['brevo_list']],
            'templateId' => $config['brevo_template'],
            'redirectionUrl' => $config['site_url'] . '/confirmation.html',
            'attributes' => ['PAGE_VERSION' => $variant, 'PAGE_TIRAGE' => $drawn ? 'oui' : 'non'],
        ]),
    ]);
    $body = curl_exec($request);
    $status = curl_getinfo($request, CURLINFO_RESPONSE_CODE);
    if ($status === 201 || $status === 204) {
        return true;
    }
    $code = is_string($body) ? (json_decode($body, true)['code'] ?? '') : '';
    if ($status === 400 && $code === 'duplicate_request') {
        return false;
    }
    throw new RuntimeException("Brevo a répondu $status (" . ($code ?: curl_error($request)) . ')');
}

date_default_timezone_set('Europe/Paris');
ini_set('display_errors', '0');

$path = getenv('FINANCYOU_LANDING_CONFIG') ?: dirname(__DIR__) . '/financyou-config.php';
if (!is_file($path)) {
    error_log("Page d'accueil : réglages absents. Créez $path d'après financyou-config.exemple.php.");
    answer(500, 'Service non configuré.');
}
$config = require $path;

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    header('Allow: POST');
    answer(405, 'Utilisez POST.');
}
if (($_SERVER['HTTP_ORIGIN'] ?? '') !== $config['site_url']) {
    answer(403, 'Origine refusée.');
}
$raw = file_get_contents('php://input', false, null, 0, MAX_BODY + 1);
$data = strlen($raw) <= MAX_BODY ? json_decode($raw, true) : null;
$event = is_array($data) ? ($data['event'] ?? null) : null;
$variant = is_array($data) ? ($data['variant'] ?? null) : null;
if (!in_array($event, ['visit', 'signup'], true) || !in_array($variant, VARIANTS, true)) {
    answer(400, 'Demande incomplète.');
}

try {
    $db = new PDO($config['db_dsn'], $config['db_user'], $config['db_password'],
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $db->exec('CREATE TABLE IF NOT EXISTS landing_counts (day CHAR(10) NOT NULL, '
        . 'event VARCHAR(20) NOT NULL, variant CHAR(1) NOT NULL, total INTEGER NOT NULL, '
        . 'PRIMARY KEY (day, event, variant))');

    if ($event === 'visit') {
        count_event($db, 'visit', $variant);
        answer(200);
    }

    $email = is_string($data['email'] ?? null) ? trim($data['email']) : '';
    if (filter_var($email, FILTER_VALIDATE_EMAIL) === false) {
        answer(400, 'Adresse e-mail invalide.');
    }
    // Plafond du jour : un robot ne doit pas épuiser le quota d'envoi de Brevo.
    $today = $db->prepare("SELECT COALESCE(SUM(total), 0) FROM landing_counts "
        . "WHERE day = ? AND event <> 'visit'");
    $today->execute([date('Y-m-d')]);
    if ((int) $today->fetchColumn() >= $config['daily_signups']) {
        error_log("Page d'accueil : plafond d'inscriptions du jour atteint (daily_signups).");
        answer(429, "Trop d'inscriptions aujourd'hui.");
    }
    $drawn = ($data['drawn'] ?? false) === true;
    if (request_confirmation($config, $email, $variant, $drawn)) {
        count_event($db, $drawn ? 'signup' : 'signup_direct', $variant);
    }
    answer(200); // même réponse si l'adresse est déjà connue : ne pas le révéler
} catch (PDOException | RuntimeException $error) {
    error_log("Page d'accueil : " . $error->getMessage());
    answer(502, "L'enregistrement a échoué.");
}
