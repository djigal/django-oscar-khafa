# Development image for the dev container. The source is bind-mounted at /app by
# docker-compose.yml, so Python/JS dependencies are installed by postCreateCommand
# (make install) rather than baked into the image.
FROM python:3.14-slim

# The slim image has no curl, make or git (make install and VS Code need them)
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl build-essential ca-certificates make git \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs gettext \
    && apt-get -y install libpq-dev gcc git git-flow vim bash-completion \
    && rm -rf /var/lib/apt/lists/*

# GitHub CLI (pull requests from the container), from GitHub's apt repository
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*


# Keeps Python from generating .pyc files in the container
ENV PYTHONDONTWRITEBYTECODE=1

# Turns off buffering for easier container logging
ENV PYTHONUNBUFFERED=1

RUN pip install --upgrade pip

WORKDIR /app

# Non-root user, same uid/gid as the host user so the files written in the bind
# mounts (/app, /workspaces, ~/.claude) stay theirs. No sudo: a system package
# goes in this Dockerfile. ~/.config/gh (gh login, mounted from the host by
# docker-compose.yml) and ~/.claude are created here so they belong to this user.
ARG USERNAME=developer
ARG USER_UID=1000
ARG USER_GID=1000
RUN groupadd --gid ${USER_GID} ${USERNAME} \
    && useradd --uid ${USER_UID} --gid ${USER_GID} -m -s /bin/bash ${USERNAME} \
    && mkdir -p /home/${USERNAME}/.config/gh /home/${USERNAME}/.claude \
    && chown -R ${USERNAME}:${USERNAME} /home/${USERNAME} /app

USER ${USERNAME}

RUN echo "source /usr/share/bash-completion/completions/git" >> /home/${USERNAME}/.bashrc
