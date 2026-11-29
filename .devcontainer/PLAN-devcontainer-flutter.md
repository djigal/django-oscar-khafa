# Un seul devcontainer pour Django (back) et Flutter (front)

## Contexte

Aujourd'hui il y a deux conteneurs, reliés par le réseau Docker `oscar` :

- **Django** (`/app/.devcontainer`)
  - image `python:3.14-slim` (Debian trixie), avec Node 20, gettext et libpq
  - utilisateur root
  - compose `../docker-compose.yml` : `django-oscar`, Postgres, RabbitMQ, Redis
  - postCreate `make install`
  - il monte déjà `~/projects/perso:/workspaces`, donc le repo Flutter est visible sous `/workspaces/openflutterecommerceapp`
- **Flutter** (`openflutterecommerceapp/.devcontainer`)
  - image `ubuntu:22.04` : Flutter 3.32.5 (web activé), Android SDK 35 / build-tools 35.0.0 / cmdline-tools 11076708, OpenJDK 17, rsync + ssh, jq, uv, CLI Claude et Copilot
  - utilisateur `developer` (uid 1000)
  - montages : `/workspace`, le repo Django sous `/workspaces/django-oscar-khafa`, volumes externes `flutter-pub-cache` et `gradle-cache`, `~/.ssh:ro`
  - postCreate `flutter pub get`

On ajoute la chaîne Flutter/Android au conteneur Django, pour travailler sur les deux projets dans une seule fenêtre VS Code.

Le CLAUDE.md et les skills Flutter (`audit`, `build-web`, `deploy-web`, `build-apk`, `deploy-apk`) attendent l'app sous `/workspace` et le back sous `/workspaces/django-oscar-khafa`. Le second chemin existe déjà : c'est le même inode que `/app`. Il manque `/workspace`.

## Choix

- **Utilisateur** : on reste en root. Le `.venv`, `/root/.claude` et `make install` en dépendent. Flutter affiche seulement un avertissement en root.
- **Dockerfile** : la chaîne Flutter va dans `.devcontainer/Dockerfile`, qui ne sert qu'au dev. `docker/prod/Dockerfile` ne change pas.
- **JDK 17** : trixie n'a plus `openjdk-17`. On le copie avec `COPY --from=eclipse-temurin:17-jdk /opt/java/openjdk /opt/java/openjdk`, ce qui garde la même version de Java que le conteneur Flutter (AGP 8.x).
- **Compose** : les ajouts vont dans `.devcontainer/docker-compose.flutter.yml`. Le `docker-compose.yml` racine reste tel quel.
- **Ancien conteneur** : le devcontainer Flutter ne change pas et reste utilisable seul.

## Modifications

### 1. `.devcontainer/Dockerfile`

On ajoute des étapes, l'existant ne change pas.

- Args : `FLUTTER_VERSION=3.32.5`, `ANDROID_COMPILE_SDK=35`, `ANDROID_BUILD_TOOLS=35.0.0`, `ANDROID_CMD_TOOLS_VERSION=11076708`
- Paquets apt en plus : `unzip xz-utils zip wget libglu1-mesa clang cmake ninja-build pkg-config libgtk-3-dev liblzma-dev rsync openssh-client jq`
- Java : on copie le JDK 17 Temurin, puis `JAVA_HOME=/opt/java/openjdk`
- Env : `FLUTTER_HOME=/opt/flutter`, `ANDROID_HOME=/opt/android-sdk`, et le `PATH` pour flutter, cmdline-tools et platform-tools
- Mêmes `RUN` que le Dockerfile Flutter :
  - clone de Flutter
  - `precache --no-ios --no-macos --no-fuchsia`, `--no-analytics`, `--enable-web`
  - cmdline-tools, `sdkmanager --licenses`
  - platform-tools, platforms et build-tools
  - `flutter doctor --android-licenses`
- Git : `git config --system --add safe.directory '*'`. Les repos appartiennent à l'uid 1000, et git refuse déjà `/workspaces/django-oscar-khafa` avec « dubious ownership ».
- Gradle : `GRADLE_USER_HOME=/root/.gradle`
- Pas de uv, Claude ni Copilot pour l'instant. On peut les ajouter sur demande.

### 2. Nouveau `.devcontainer/docker-compose.flutter.yml`

Surcharge du service `django-oscar` :

```yaml
services:
  django-oscar:
    volumes:
      - ${FLUTTER_PROJECT_PATH:-~/projects/perso/openflutterecommerceapp}:/workspace:cached
      - flutter-pub-cache:/root/.pub-cache
      - gradle-cache:/root/.gradle
      - ~/.ssh:/root/.ssh-host:ro
volumes:
  flutter-pub-cache: { external: true }
  gradle-cache: { external: true }
```

`~/.ssh` est monté sous `/root/.ssh-host` puis copié au postCreate. ssh refuse des clés de l'uid 1000 lues par root.

### 3. `.devcontainer/devcontainer.json`

- `name` : "Khafa (Django Oscar + Flutter)"
- `dockerComposeFile` : `["../docker-compose.yml", "docker-compose.flutter.yml"]`
- `initializeCommand` : on garde la création du réseau `oscar` (pas encore commitée) et on y ajoute `docker volume create flutter-pub-cache`, `docker volume create gradle-cache`.
- `postCreateCommand` : `make install`, puis `cd /workspace && flutter pub get`, puis la copie de `.ssh-host` vers `/root/.ssh` avec les chmod 700/600.
- `forwardPorts` : `[8000, 8080]`.
  - 8000 pour `runserver`
  - 8080 pour `flutter run -d web-server --web-port 8080`
  - dans un seul conteneur, l'app web joint l'API sur `http://localhost:8000`
- Extensions : on fusionne les deux listes (Dart/Flutter, GitLens, Git Graph, spell checker, Python, Pylance, debugpy, Ruff, Makefile).
- Réglages : `dart.flutterSdkPath`, `dart.sdkPath`, `[dart]` formatOnSave.
- `workspaceFolder` reste `/app`.

### 4. Nouveau `.devcontainer/khafa.code-workspace`

Un workspace multi-root avec `/app` (Django) et `/workspace` (Flutter). On l'ouvre via File > Open Workspace from File.

### 5. Documentation

- `CLAUDE.md` : le devcontainer contient aussi Flutter, l'app est sous `/workspace`, l'API sur `localhost:8000`.
- Le CLAUDE.md du repo Flutter (l. 129 et 202) est dans l'autre repo : je propose la modif sans la commiter.

## Points à surveiller

- **Taille** : l'image passe d'environ 1 Go à 4–5 Go, et le premier build prend une dizaine de minutes.
- **deploy-apk** : le téléphone doit être joignable par adb en réseau (aucun USB n'est passé), comme dans le conteneur Flutter actuel.
- **Dépendances GTK** : sur trixie, il peut manquer un paquet pour `flutter test` en headless. On l'ajoute si `flutter doctor` le réclame.
- **~/.claude** : il est monté `:ro` dans `docker-compose.yml`, alors que la CLI Claude y écrit (plans, historique). Je propose de passer ce montage en rw.

## Vérification

1. Rebuild Container dans VS Code : `make install` et `flutter pub get` passent.
2. Outils : `flutter doctor -v` (Android et web OK), `java -version` (17), `python --version`, `node -v`.
3. Back : `cd /app/sandbox && ./manage.py test apps.api`, puis `runserver 0.0.0.0:8000`.
4. Front :
   - `cd /workspace && flutter analyze && flutter test`
   - `flutter run -d web-server --web-port 8080 --dart-define=API_BASE_URL=http://localhost:8000`
   - les produits s'affichent sur `localhost:8080`
5. APK : `flutter build apk --release --target-platform android-arm64` aboutit.
6. Git et ssh : `git -C /workspace status` et `git -C /app status` passent sans « dubious ownership », et `ssh -T <serveur>` marche.
