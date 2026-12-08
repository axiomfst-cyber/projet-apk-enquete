# Enquête locative – Libreville & Akanda

Application de collecte d'enquêtes locatives. Le dépôt contient actuellement le backend FastAPI et son Blueprint Render. L'archive complète du projet Android/Capacitor modifié est fournie séparément dans cette conversation.

## Déploiement Render

1. Dans Render, choisir **New → Blueprint**.
2. Connecter GitHub puis sélectionner `axiomfst-cyber/projet-apk-enquete`.
3. Render lit le fichier `render.yaml` et propose l'API `enquete-locative-api` ainsi que PostgreSQL `enquete-locative-db`.
4. Vérifier les ressources et lancer la création. Render génère automatiquement `JWT_SECRET` et `ADMIN_BOOTSTRAP_TOKEN`.
5. Après déploiement, vérifier `https://VOTRE-API.onrender.com/health` puis consulter `https://VOTRE-API.onrender.com/docs`.

### Important : offre gratuite

Le Blueprint est réglé sur les offres gratuites pour permettre un essai. Ne pas y stocker de vraies données d'enquête : les services web gratuits s'endorment après 15 minutes d'inactivité et les bases PostgreSQL gratuites expirent après 30 jours ; passé le délai de grâce, Render supprime la base et ses données. Avant le terrain, il faut passer PostgreSQL à un plan durable et prévoir des sauvegardes. Voir https://render.com/docs/free.

## Comptes des enquêteurs

Aucun mot de passe n'est préinstallé. Le coordinateur crée un compte par code E1 à E10 depuis l'API protégée par la clé `ADMIN_BOOTSTRAP_TOKEN`, disponible dans l'environnement du service Render.

Exemple PowerShell (à répéter pour chaque enquêteur, avec un mot de passe différent de 12 caractères minimum) :

```powershell
$API = "https://VOTRE-API.onrender.com"
$ADMIN = "VOTRE_ADMIN_BOOTSTRAP_TOKEN"
$PASSWORD = Read-Host "Mot de passe E1" -AsSecureString
$PLAIN = [System.Net.NetworkCredential]::new("", $PASSWORD).Password
$BODY = @{ code = "E1"; password = $PLAIN; active = $true } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$API/api/admin/enumerators" -Headers @{ "X-Admin-Key" = $ADMIN } -ContentType "application/json" -Body $BODY
```

Ne jamais placer la clé ou les mots de passe dans GitHub, dans un fichier partagé ou dans le code.

## API disponible

- `POST /api/auth/login` : authentification d'un enquêteur.
- `POST /api/sync` : envoi idempotent d'une fiche terminée ou d'un refus, avec jeton Bearer.
- `GET /api/admin/surveys` : export JSON centralisé, protégé par `X-Admin-Key`.
- `GET /api/admin/stats` : statistiques agrégées, protégées.
- `GET /api/admin/enumerators` : comptes existants, sans mots de passe.
- `GET /health` : contrôle de disponibilité.

Les brouillons restent sur le téléphone ; les fiches synchronisées sont stockées dans PostgreSQL. Le projet mobile conserve l'export JSON local pour les périodes sans réseau.

## Confidentialité

Les fiches peuvent contenir les réponses et coordonnées GPS collectées. Limiter strictement l'accès à la clé administrateur. Le questionnaire reste anonyme : ne demander aucun nom, téléphone ou adresse exacte aux répondants.
