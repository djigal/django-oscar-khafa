# Devcontainer en utilisateur non-root `developer`

## Context
Le conteneur de dev (`django-oscar`, `.devcontainer/Dockerfile`) tourne en root : tout ce qui s'y exécute (VS Code, Claude Code, `make install`, postinstall npm/pip) est root. C'est un problème parce qu'il y a des bind mounts en écriture (`/app`, `/workspaces`, `~/.claude`). Concrètement, 200 fichiers de `/app` appartiennent déjà à root (`.venv`, `.git`), alors que l'utilisateur de l'hôte est en uid 1000. Objectif : travailler en `developer` (uid/gid 1000), comme le devcontainer Flutter (`/workspaces/openflutterecommerceapp/.devcontainer/Dockerfile` l. 75-84, `remoteUser: developer`).

Décisions prises :
- **Prod inchangée** : `docker/prod/Dockerfile` tourne déjà en non-root (`django`, uid 10001, media de l'hôte chowné à 10001). Le `Dockerfile` racine (legacy upstream, `heroku.yml`) est lui aussi déjà non-root (`USER django`).
- **Pas de sudo** pour `developer`. Un paquet système s'ajoute dans le Dockerfile, puis rebuild.

## Changements (branche `feature/devcontainer-developer`, depuis `master`)

1. **`.devcontainer/Dockerfile`** : à la fin, même bloc que Flutter.
   ```dockerfile
   ARG USERNAME=developer
   ARG USER_UID=1000
   ARG USER_GID=1000
   RUN groupadd --gid ${USER_GID} ${USERNAME} \
       && useradd --uid ${USER_UID} --gid ${USER_GID} -m -s /bin/bash ${USERNAME} \
       && mkdir -p /home/${USERNAME}/.config/gh /home/${USERNAME}/.claude \
       && chown -R ${USERNAME}:${USERNAME} /home/${USERNAME} /app
   USER ${USERNAME}
   RUN echo "source /usr/share/bash-completion/completions/git" >> ~/.bashrc
   ```
   - `~/.config/gh` et `~/.claude` sont créés dans l'image, pour que les points de montage appartiennent à `developer`.
   - `pip install --upgrade pip` reste avant `USER`. `make install` installe déjà dans `/app/.venv` (Makefile l. 5), donc rien à changer côté Python ou npm.

2. **`docker-compose.yml`** (service `django-oscar`) :
   - `build.args` : `USERNAME: developer`, `USER_UID: "1000"`, `USER_GID: "1000"`.
   - Montages de `/root/...` vers `/home/developer/...` : `.pypirc`, `.pip`, `.claude`.
   - **Login gh partagé avec l'hôte** : `~/.config/gh:/home/developer/.config/gh`. Le volume nommé `gh-config` (#3) est supprimé, avec sa déclaration `volumes:`. Le conteneur réutilise le login gh de l'hôte, et un `gh auth login` lancé dans le conteneur écrit le token dans le `~/.config/gh` de l'hôte. C'est l'inverse du choix de #3, où le login restait dans le conteneur.
   - `user: developer`, pour que `docker compose exec` ne repasse pas en root.

3. **`.devcontainer/devcontainer.json`** : `"remoteUser": "developer"`.

4. **CLAUDE.md** : rien à changer. Aucune mention de `/root` côté dev.

## À faire une fois sur l'hôte (avant le rebuild)
- **Fichiers créés en root** : `sudo chown -R 1000:1000 ~/projects/perso/django-oscar-khafa`. C'est le dossier monté en `/app` : 200 fichiers root, dans `.venv` et `.git`. Faire de même pour les autres projets de `~/projects/perso` touchés depuis ce conteneur (`find ~/projects/perso -user 0`).
- **`~/.config/gh`** : `mkdir -p ~/.config/gh` avant le premier `up`. S'il est absent, Docker le crée appartenant à root et `developer` ne peut pas y écrire. Ensuite, `gh auth login` sur l'hôte (ou dans le conteneur) vaut pour les deux.
- **Ancien volume `gh-config`** : il n'est plus utilisé, on peut le supprimer (`docker volume rm <projet>_gh-config`).
- **`~/.claude`** : il appartient déjà à 1000 sur l'hôte, rien à faire.
- **Postgres et RabbitMQ** (`./volumes/...`) : leurs images gèrent leur propre uid, aucun impact.

## Vérification
- Rebuild du devcontainer (« Rebuild Container »), puis `id`, qui doit donner `uid=1000(developer)`, et `echo $HOME`, qui doit donner `/home/developer`.
- `make install`, puis `pytest --sqlite -q tests/unit` et `cd sandbox && ./manage.py test apps.api`.
- `gh auth status` dans le conteneur : il doit montrer le même compte que sur l'hôte, sans nouveau login. Vérifier aussi `ls -ld ~/.config/gh` en `developer`.
- Claude Code dans le conteneur : la mémoire est lue dans `/home/developer/.claude/projects/-app/`.
- Sur l'hôte : `find ~/projects/perso/django-oscar-khafa -user 0 | wc -l` doit donner 0 après une session de travail.
