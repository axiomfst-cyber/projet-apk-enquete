# Enquête locative – Libreville & Akanda

Plateforme de collecte d'enquêtes locatives, avec application de terrain web/Android hors connexion, API FastAPI et tableau de bord coordinateur. Le questionnaire et ses règles conditionnelles proviennent de l'application d'origine et sont conservés.

## État du projet

- Le navigateur et l'application Android affichent le questionnaire existant; les fiches continuent d'être enregistrées localement dans `localStorage` et recopiées dans IndexedDB, qui peut les restaurer si le stockage historique manque.
- La connexion initiale demande Internet. Une session JWT est conservée sur l'appareil afin de pouvoir continuer la collecte hors connexion; à son expiration, il faut se reconnecter avant de synchroniser.
- À la création ou à la modification d'une fiche, la synchronisation tente de l'envoyer à l'API. Elle reprend au retour du réseau. Le serveur déduplique par UUID local et refuse une modification fondée sur une ancienne version. En cas de conflit, la copie locale reste conservée et son envoi s'arrête jusqu'à résolution; elle n'écrase pas la copie serveur.
- Le compte coordinateur ouvre le tableau de bord à `/coordinateur.html`. Il peut filtrer, consulter les détails et les coordonnées, voir la répartition des points GPS, puis exporter CSV ou JSON.
- Aucun mot de passe n'est préinstallé. Les onze comptes (E1 à E10 et Coordinateur) sont configurés avec des secrets individuels hors du dépôt.

## Architecture

```text
backend/app/main.py        API FastAPI, authentification et droits
backend/migrations/        migrations Alembic
backend/tests/             tests automatisés de l'API
www/index.html             questionnaire enquêteur (source Capacitor)
www/coordinateur.html      tableau de bord coordinateur
www/web-runtime.js         connexion, IndexedDB et synchronisation
android/                   projet Capacitor Android d'origine
render.yaml                API Python et PostgreSQL Render
```

FastAPI sert le frontend et l'API sur le même domaine. PostgreSQL stocke les comptes, profils enquêteurs et fiches. Le champ des réponses conserve toutes les clés du questionnaire; les métadonnées, l'état, les dates et le GPS sont également indexés dans des colonnes distinctes.

## Lancer en local

Prérequis : Python 3.12+, Node.js 22+ (compilation Android uniquement), Java/Android SDK pour l'APK, et PostgreSQL pour un environnement proche de Render.

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Dans `backend/.env`, renseigner une URL PostgreSQL locale et deux secrets distincts générés aléatoirement (au moins 32 caractères) dans `JWT_SECRET` et `ADMIN_BOOTSTRAP_TOKEN`. Puis :

```powershell
alembic -c alembic.ini upgrade head
uvicorn app.main:app --reload --env-file .env
```

Ouvrir `http://127.0.0.1:8000/`. En développement, la documentation OpenAPI est à `/docs`. En production, `/docs` et `/redoc` sont désactivés.

## Initialiser les comptes

Créez d'abord le compte `COORDINATEUR`, puis E1 à E10. Chaque mot de passe doit être propre à son compte et comporter au moins 12 caractères. L'API ne contient aucun mot de passe par défaut. Le jeton d'initialisation est fourni dans l'environnement du service Render sous `ADMIN_BOOTSTRAP_TOKEN`.

Exemple PowerShell :

```powershell
$API = "https://VOTRE-SERVICE.onrender.com"
$ADMIN = Read-Host "Clé ADMIN_BOOTSTRAP_TOKEN" -AsSecureString
$ADMIN_TEXT = [System.Net.NetworkCredential]::new("", $ADMIN).Password
function New-EnqueteAccount($Code) {
  $SecurePassword = Read-Host "Mot de passe individuel pour $Code" -AsSecureString
  $PlainPassword = [System.Net.NetworkCredential]::new("", $SecurePassword).Password
  $Body = @{ code = $Code; password = $PlainPassword; active = $true } | ConvertTo-Json
  Invoke-RestMethod -Method Post -Uri "$API/api/admin/accounts" `
    -Headers @{ "X-Admin-Key" = $ADMIN_TEXT } -