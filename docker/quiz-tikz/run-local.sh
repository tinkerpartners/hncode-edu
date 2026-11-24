#!/bin/sh
# Start the renderer on an internal network: no internet, no volumes, no secrets.
set -e
docker network inspect hncode-tikz >/dev/null 2>&1 || docker network create --internal hncode-tikz
docker rm -f hncode-quiz-tikz >/dev/null 2>&1 || true
docker run -d --name hncode-quiz-tikz --network hncode-tikz --restart unless-stopped \
    --read-only --tmpfs /tmp:rw,size=256m,mode=1777 --memory 1500m --memory-swap 1500m \
    --cpus 2 --pids-limit 96 --cap-drop ALL --security-opt no-new-privileges \
    hncode-quiz-tikz:dev
echo 'Connect the web container: docker network connect hncode-tikz <web>'
echo 'and set QUIZ_TIKZ_URL=http://hncode-quiz-tikz:8080/'
