#!/bin/bash
# Print only non-secret deployment metadata. Run from the Compose directory.
set -euo pipefail
project=${1:?Compose project name required}
component=${2:?server or judgehost required}
compose=(docker compose --project-name "$project")
docker --version
docker compose version
"${compose[@]}" images
containers=$("${compose[@]}" ps --quiet)
while read -r container; do
    docker inspect --format '{{.Name}} image={{.Config.Image}} image_id={{.Image}}' "$container"
done <<< "$containers"

case "$component" in
    server)
        # DOMjudge 9 stores active compile bundles in immutable_executable,
        # with individual file contents in executable_file.
        "${compose[@]}" exec -T mariadb sh -eu -c '
            export MYSQL_PWD="$(cat /run/secrets/mysql_root_password)"
            exec mariadb --user=root --batch domjudge --execute "$1"
        ' sh "SELECT e.execid, e.description, i.hash AS bundle_md5,
                     f.filename, SHA2(f.file_content,256) AS file_sha256
              FROM executable e
              JOIN immutable_executable i ON i.immutable_execid=e.immutable_execid
              JOIN executable_file f ON f.immutable_execid=i.immutable_execid
              WHERE e.type='compile' ORDER BY e.execid,f.filename;"
        ;;
    judgehost)
        # All judgedaemons run the same image. Outside a judging their chroot has no /proc, which the
        # JVM needs, so the report runs in a separate throwaway container of that image with /proc
        # mounted (no network): the running daemons are not touched.
        image=$("${compose[@]}" config --images | sort -u | tail -n 1)  # sort reads all: no SIGPIPE under pipefail
        printf '\nimage %s\n' "$image"
        docker run --rm --privileged --network none --entrypoint /bin/bash "$image" -eu -c '
            sha256sum /opt/domjudge/judgehost/lib/judge/compile.sh
            test -d /chroot/domjudge
            mount -t proc proc /chroot/domjudge/proc
            trap "umount /chroot/domjudge/proc" EXIT
            echo "Submission chroot package versions:"
            chroot /chroot/domjudge dpkg-query -W \
                -f="\${binary:Package}\t\${Version}\n"
            echo "Submission compiler and runtime versions:"
            chroot /chroot/domjudge sh -eu -c '\''
                for compiler in gcc g++ gcc-14 g++-14 javac java python3 pypy3 kotlinc; do
                    if command -v "$compiler" >/dev/null 2>&1; then
                        echo "--- $compiler ---"
                        # kotlinc only knows -version; a failure is reported, not fatal.
                        case "$compiler" in
                            kotlinc) "$compiler" -version 2>&1 || echo "(failed)" ;;
                            *) "$compiler" --version 2>&1 || echo "(failed)" ;;
                        esac
                    fi
                done
            '\''
        '
        ;;
    *) echo "Unknown component: $component" >&2; exit 2 ;;
esac
