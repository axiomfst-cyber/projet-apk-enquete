# Enquête locative – projet pour fabriquer l'APK

Ce dossier contient l'application des enquêteurs sous forme de projet Android (Capacitor).
Il suffit de le compiler une fois sur un ordinateur pour obtenir un fichier `.apk`, à copier ensuite sur les téléphones.

## Contenu
- `www/index.html` : l'application (questionnaire + fiches + export). C'est le seul fichier à modifier si vous voulez changer quelque chose.
- `android/` : le projet Android déjà généré (icône comprise).
- `Centralisation_coordinateur.html` : page pour VOUS (import des fichiers des enquêteurs, export CSV). À ouvrir dans Chrome sur un ordinateur. Ne se met pas dans l'APK.

## 1. Installer les outils (une seule fois, sur l'ordinateur)
1. **Node.js** version 22 ou plus récente (https://nodejs.org, version LTS).
2. **Android Studio** récent (https://developer.android.com/studio). Au premier lancement, laissez-le installer le SDK Android et le JDK qu'il propose. Le projet utilise Android SDK 35 : acceptez l'installation si Android Studio la demande.
3. Une connexion Internet est nécessaire pour cette étape et pour la première compilation (téléchargement de Gradle et des bibliothèques).

## 2. Préparer le projet
Ouvrez un terminal (Invite de commandes / PowerShell / Terminal) **dans ce dossier**, puis :

```
npm install
npx cap sync android
```

## 3. Fabriquer l'APK
**Méthode A – Android Studio**
1. `npx cap open android` (ou, dans Android Studio : File > Open > dossier `android`).
2. Attendez la fin de « Gradle sync » (barre en bas). Si Android Studio propose de mettre à jour Gradle ou le plugin Android, acceptez.
3. Menu **Build > Build Bundle(s) / APK(s) > Build APK(s)**.
4. Cliquez sur « locate » dans la notification : le fichier est `app-debug.apk`.

**Méthode B – ligne de commande**
```
cd android
gradlew.bat assembleDebug        (Windows)
./gradlew assembleDebug          (Mac / Linux)
```
Résultat : `android/app/build/outputs/apk/debug/app-debug.apk`

## 4. Installer sur les téléphones Android
1. Copiez `app-debug.apk` sur chaque téléphone (câble USB, WhatsApp, clé USB…).
2. Ouvrez le fichier. Android demande d'autoriser l'installation depuis cette source : acceptez (« Sources inconnues »).
3. Lancez « Enquête locative », choisissez le code enquêteur (E1 à E10). L'application fonctionne ensuite **sans connexion**.

## Utilisation sur le terrain
- **Barre de navigation** en bas : Accueil, Fiche de sondage, Mes fiches, Envoi, Plus (réglages et consignes).
- **GPS** : la position est capturée automatiquement à l'ouverture d'une nouvelle fiche (le téléphone demande l'autorisation de localisation la 1re fois : choisir « Précise / Pendant l'utilisation de l'appli »). Elle peut être mise à jour tant que la fiche est en brouillon. Pas besoin d'Internet, mais il faut activer la localisation du téléphone ; en intérieur la précision peut être faible.
- Une fiche par personne interrogée, numérotée automatiquement (E3-001, E3-002…).
- Bouton **Exporter / partager** : ouvre le menu de partage Android (WhatsApp, email, Drive…) pour envoyer le fichier `fiches_E3_….json`.
- Bouton **Télécharger** : enregistre le fichier dans `Documents/EnqueteLocative/` (si Android l'interdit, le menu de partage s'ouvre à la place).
- Réglages (⚙) : option « copie de sécurité après chaque fiche terminée ».
- Côté coordinateur : importez tous les fichiers `.json` dans `Centralisation_coordinateur.html`, puis exportez le CSV pour Excel.

## ⚠ Points importants
- **Ne désinstallez pas l'application avant d'avoir exporté les fiches** : la désinstallation efface les données du téléphone.
- **Compilez toujours sur le même ordinateur.** Un APK « debug » est signé avec une clé propre à chaque ordinateur ; installer un APK compilé ailleurs par-dessus l'ancien est refusé par Android (il faudrait désinstaller, donc perdre les fiches non exportées). Exportez toujours les fiches avant de changer 