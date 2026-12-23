#!/bin/bash
# run one noca command line inside the noca distro with its PATH and Docker socket
export PATH="$HOME/.local/bin:$PATH" DOCKER_HOST="unix:///var/run/docker.sock"
eval "$@"
