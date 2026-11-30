#!/usr/bin/env bash
set -Eeuo pipefail

umask 027
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
CONFIG_FILE="$SCRIPT_DIR/backup.conf"
EXCLUDE_FILE="$SCRIPT_DIR/exclude-root.txt"

BACKUP_ROOT="/mnt/HDD6T/commonbkp"
BACKUP_MOUNT="/mnt/HDD6T"
BACKUP_MOUNT_UUID="00a8921e-3ee3-4664-907c-d15bcfea6782"
MEDIA_MOUNT="/mnt/HDD14T"
MEDIA_MOUNT_UUID="986e4336-57c3-487b-a19b-c9fc54dee560"
KEEP_GENERATIONS=3
MIN_FREE_GIB=100
BARK_SERVER="xuau-bark-server.onrender.com"
BARK_TOKEN=""

if [[ -f "$CONFIG_FILE" ]]; then
    # shellcheck source=/dev/null
    source "$CONFIG_FILE"
fi

BACKUP_PROFILE=all
CHECK_ONLY=0
while (( $# )); do
    case "$1" in
        --check) CHECK_ONLY=1; shift ;;
        --profile)
            [[ $# -ge 2 ]] || { printf '缺少 --profile 参数\n' >&2; exit 2; }
            BACKUP_PROFILE=$2; shift 2 ;;
        *) printf '用法：%s [--check] [--profile system|media|all]\n' "$0" >&2; exit 2 ;;
    esac
done
case "$BACKUP_PROFILE" in
    system|media|all) ;;
    *) printf '未知备份组：%s\n' "$BACKUP_PROFILE" >&2; exit 2 ;;
esac

# Keep independent retention domains; legacy complete sets stay at the root.
BACKUP_BASE=$BACKUP_ROOT
BACKUP_ROOT="$BACKUP_BASE/$BACKUP_PROFILE"
KEEP_GENERATIONS=${KEEP_GENERATIONS:-3}
case "$BACKUP_PROFILE" in
    system) KEEP_GENERATIONS=${SYSTEM_KEEP_GENERATIONS:-$KEEP_GENERATIONS} ;;
    media) KEEP_GENERATIONS=${MEDIA_KEEP_GENERATIONS:-$KEEP_GENERATIONS} ;;
esac
HOST_SHORT=$(hostname -s)
SAFE_HOST=${HOST_SHORT//[^a-zA-Z0-9_.-]/_}
BACKUP_ID=$(date +"%Y%m%d-%H%M%S")
SET_NAME="backupset-${SAFE_HOST}-${BACKUP_ID}"
STAGING_DIR="$BACKUP_ROOT/.partial-${SAFE_HOST}-${BACKUP_ID}"
FINAL_DIR="$BACKUP_ROOT/$SET_NAME"
BACKUP_STARTED=0
BACKUP_PUBLISHED=0
BACKUP_PHASE=preflight
SNAPSHOT_ROOT=""

log() {
    printf '%s %s\n' "$(date --iso-8601=seconds)" "$*"
}

notify_bark() {
    local title=$1
    local body=$2
    [[ -n "$BARK_SERVER" && -n "$BARK_TOKEN" ]] || return 0
    local response
    response=$(printf '%s\0' "$BARK_TOKEN" "$title" "$body" |
        python3 -c 'import sys,json; key,title,body,_=sys.stdin.buffer.read().decode().split("\0"); print(json.dumps({"device_key":key,"title":title,"body":body,"group":"Server"}))' |
        curl --fail --silent --show-error --connect-timeout 10 --max-time 120 \
            --retry 2 --retry-delay 5 --retry-max-time 360 \
            --json @- "https://${BARK_SERVER}/push") || return 1
    printf '%s' "$response" | python3 -c 'import sys,json; data=json.load(sys.stdin); code=data.get("code"); sys.exit(0 if code==200 else "Bark returned code %s" % code)'
}

on_error() {
    local rc=$?
    local line=${BASH_LINENO[0]:-unknown}
    trap - ERR INT TERM
    if (( BACKUP_PUBLISHED )); then
        log "备份已发布，但收尾失败：阶段=$BACKUP_PHASE，退出码=$rc，行=$line；完整备份保留：$FINAL_DIR" >&2
        notify_bark "ServerBackupPostprocessFailed" "${SAFE_HOST}-${BACKUP_PROFILE}-${BACKUP_ID}; backup published; phase=${BACKUP_PHASE}; exit=${rc}; line=${line}" || true
    elif (( BACKUP_STARTED )); then
        log "备份失败：阶段=$BACKUP_PHASE，退出码=$rc，行=$line；旧备份未清理，临时目录保留：$STAGING_DIR" >&2
        notify_bark "ServerBackupFailed" "${SAFE_HOST}-${BACKUP_PROFILE}-${BACKUP_ID}; phase=${BACKUP_PHASE}; exit=${rc}; line=${line}" || true
    else
        log "备份在前置检查阶段失败：退出码=$rc，行=$line；尚未写入备份数据" >&2
    fi
    exit "$rc"
}
on_signal() {
    if (( BACKUP_STARTED )); then
        log "备份被信号中断；旧备份未清理，临时目录保留：$STAGING_DIR" >&2
        notify_bark "ServerBackupFailed" "${SAFE_HOST}-${BACKUP_PROFILE}-${BACKUP_ID}; phase=${BACKUP_PHASE}; interrupted" || true
    else
        log "备份在前置检查阶段被中断；尚未写入备份数据" >&2
    fi
    exit 130
}
trap on_error ERR
trap on_signal INT TERM

require_command() {
    command -v "$1" >/dev/null 2>&1 || {
        log "缺少必需命令：$1" >&2
        return 1
    }
}

mounted_uuid() {
    findmnt -rn -o UUID -T "$1"
}

require_exact_mount() {
    local path=$1
    local expected_uuid=$2
    local actual_target actual_uuid
    actual_target=$(findmnt -rn -o TARGET -T "$path")
    actual_uuid=$(mounted_uuid "$path")
    [[ "$actual_target" == "$path" ]] || {
        log "$path 不是独立挂载点，实际落在 $actual_target" >&2
        return 1
    }
    [[ "$actual_uuid" == "$expected_uuid" ]] || {
        log "$path UUID 不符：期望 $expected_uuid，实际 $actual_uuid" >&2
        return 1
    }
    [[ -w "$path" ]] || {
        log "$path 不可写" >&2
        return 1
    }
}

require_path_on_mount() {
    local path=$1
    local expected_target=$2
    local expected_uuid=$3
    local actual_target actual_uuid
    actual_target=$(findmnt -rn -o TARGET -T "$path")
    actual_uuid=$(mounted_uuid "$path")
    [[ "$actual_target" == "$expected_target" && "$actual_uuid" == "$expected_uuid" ]] || {
        log "$path 不在预期文件系统上：目标=$actual_target，UUID=$actual_uuid" >&2
        return 1
    }
}

validate_configuration() {
    [[ "$KEEP_GENERATIONS" =~ ^[1-9][0-9]*$ ]] || {
        log "KEEP_GENERATIONS 必须是大于 0 的整数" >&2
        return 1
    }
    [[ "$MIN_FREE_GIB" =~ ^[1-9][0-9]*$ ]] || {
        log "MIN_FREE_GIB 必须是大于 0 的整数" >&2
        return 1
    }
    [[ "$BACKUP_ROOT" != "$BACKUP_MOUNT" ]] || {
        log "BACKUP_ROOT 不能直接等于 BACKUP_MOUNT" >&2
        return 1
    }
    case "$BACKUP_ROOT/" in
        "$BACKUP_MOUNT"/*) ;;
        *)
            log "BACKUP_ROOT 必须位于 BACKUP_MOUNT 内" >&2
            return 1
            ;;
    esac
}

check_free_space() {
    local available required minimum_bytes reference_bytes=0 newest_set
    available=$(df --output=avail -B1 "$BACKUP_MOUNT" | awk 'NR==2 {print $1}')
    minimum_bytes=$((MIN_FREE_GIB * 1024 * 1024 * 1024))

    newest_set=$(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
        -name "backupset-${SAFE_HOST}-*" -printf '%f\n' | sort -r | head -n 1 || true)
    if [[ -n "$newest_set" && -f "$BACKUP_ROOT/$newest_set/COMPLETE" ]]; then
        reference_bytes=$(du -sb "$BACKUP_ROOT/$newest_set" | awk '{print $1}')
    else
        reference_bytes=$(find "$BACKUP_ROOT" -maxdepth 1 -type f \
            \( -name 'Ubuntubkp-*.tgz' -o -name 'Sdd128bkp-*.tgz' \
               -o -name 'Photosbkp-*.tgz' -o -name 'wechat-*.tgz' \) \
            -printf '%s\n' | awk '{sum += $1} END {print sum + 0}')
    fi

    required=$((reference_bytes + reference_bytes / 5))
    (( required < minimum_bytes )) && required=$minimum_bytes
    (( available >= required )) || {
        log "HDD6T 空间不足：可用 $available 字节，要求至少 $required 字节" >&2
        return 1
    }
    log "空间检查通过：可用 $available 字节，最低要求 $required 字节"
}

save_required_output() {
    local output=$1
    shift
    "$@" >"$output"
    [[ -s "$output" ]] || {
        log "必需的恢复信息为空：$output" >&2
        return 1
    }
}

save_optional_output() {
    local output=$1
    shift
    if ! "$@" >"$output" 2>"${output}.stderr"; then
        log "警告：可选恢复信息采集失败：$*" >&2
    fi
}

collect_metadata() {
    local metadata=$STAGING_DIR/system-metadata
    local root_source root_parent root_disk disk disk_name
    mkdir -p "$metadata"

    root_source=$(readlink -f "$(findmnt -rn -o SOURCE -T /)")
    root_parent=$(lsblk -ndo PKNAME "$root_source")
    [[ -n "$root_parent" ]] || {
        log "无法识别根分区 $root_source 的父磁盘" >&2
        return 1
    }
    root_disk="/dev/$root_parent"

    {
        printf 'backup_id=%s\n' "$BACKUP_ID"
        printf 'hostname=%s\n' "$HOST_SHORT"
        printf 'root_source=%s\n' "$root_source"
        printf 'root_disk=%s\n' "$root_disk"
        printf 'services_path_source=%s\n' "$(findmnt -rn -o SOURCE -T /mnt/SDD128G)"
        printf 'services_path_mount_target=%s\n' "$(findmnt -rn -o TARGET -T /mnt/SDD128G)"
    } >"$metadata/root-device.txt"

    save_required_output "$metadata/sfdisk-root.dump" sfdisk --dump "$root_disk"
    save_required_output "$metadata/lsblk.txt" lsblk -O
    save_required_output "$metadata/lsblk.json" lsblk -J -O
    save_required_output "$metadata/blkid.txt" blkid
    save_required_output "$metadata/findmnt.txt" findmnt --all
    cp --preserve=all /etc/fstab "$metadata/fstab"
    cp --preserve=all /etc/os-release "$metadata/os-release"
    cp --preserve=all "$SCRIPT_DIR/RESTORE.md" "$metadata/RESTORE.md"
    cp --archive /etc/apt "$metadata/etc-apt"

    dpkg-query -W -f='${binary:Package}\t${Version}\t${Architecture}\n' \
        >"$metadata/packages.tsv"
    [[ -s "$metadata/packages.tsv" ]]
    dpkg --get-selections >"$metadata/dpkg-selections.txt"
    apt-mark showmanual >"$metadata/apt-manual.txt"
    uname -a >"$metadata/uname.txt"
    hostnamectl >"$metadata/hostnamectl.txt"

    while read -r disk; do
        [[ "$disk" == "$root_disk" ]] && continue
        disk_name=${disk#/dev/}
        save_optional_output "$metadata/sfdisk-${disk_name}.dump" sfdisk --dump "$disk"
    done < <(lsblk -dnpo NAME,TYPE | awk '$2 == "disk" {print $1}')

    save_optional_output "$metadata/efibootmgr.txt" efibootmgr -v
    save_optional_output "$metadata/root-crontab.txt" crontab -l
    save_optional_output "$metadata/docker-version.txt" docker version
    save_optional_output "$metadata/docker-info.txt" docker info
    save_optional_output "$metadata/docker-containers.txt" docker ps -a --no-trunc
    save_optional_output "$metadata/docker-images.txt" docker image ls --digests --no-trunc
    save_optional_output "$metadata/docker-volumes.txt" docker volume ls
    save_optional_output "$metadata/docker-mounts.txt" docker inspect \
        --format '{{.Name}}{{range .Mounts}}{{printf "\\n  %s <- %s (%s)" .Destination .Source .Type}}{{end}}{{println}}' \
        $(docker ps -aq)

    log "系统恢复信息已采集到 $metadata"
}

tar_changed_directories_only() {
    local diagnostic=$1
    local line path
    local changed=0

    while IFS= read -r line; do
        case "$line" in
            "tar: Removing leading \`/' from member names"|\
            "tar: Removing leading \`/' from hard link targets"|\
            tar:\ *:\ socket\ ignored)
                ;;
            tar:\ *:\ file\ changed\ as\ we\ read\ it)
                path=${line#tar: }
                path=${path%: file changed as we read it}
                [[ -d "$path" && ! -L "$path" ]] || return 1
                changed=1
                ;;
            *)
                return 1
                ;;
        esac
    done <"$diagnostic"

    (( changed ))
}

snapshot_frigate_database() {
    local source=/mnt/SDD128G/frigate/frigate.db
    [[ -f "$source" ]] || return 0
    SNAPSHOT_ROOT="$STAGING_DIR/.sqlite-snapshots"
    local target="$SNAPSHOT_ROOT/${source#/}"
    mkdir -p -- "$(dirname -- "$target")"
    log "开始创建 Frigate SQLite 在线一致性快照"
    python3 - "$source" "$target" <<'PY'
import os
from pathlib import Path
import sqlite3
import shutil
import sys
import time

source, target = sys.argv[1:]
deadline = time.monotonic() + 1800

def progress(status, remaining, total):
    if time.monotonic() > deadline:
        raise TimeoutError("Frigate database snapshot exceeded 30 minutes")

with sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True, timeout=30) as live:
    # Pin one WAL read snapshot so continuous Frigate writes cannot restart
    # the multi-page copy indefinitely. Writers remain online in WAL mode.
    live.execute("BEGIN")
    live.execute("SELECT count(*) FROM sqlite_master").fetchone()
    with sqlite3.connect(target) as snapshot:
        live.backup(snapshot, pages=4096, progress=progress, sleep=0.1)
        result = snapshot.execute("PRAGMA quick_check").fetchall()
        if result != [("ok",)]:
            raise RuntimeError("Frigate snapshot failed quick_check: %r" % (result,))
stat = os.stat(source)
os.chown(target, stat.st_uid, stat.st_gid)
shutil.copystat(source, target)
PY
    sync -f "$target"
    log "Frigate SQLite 快照及 quick_check 校验通过"
}

create_archive() {
    local source=$1
    local archive_base=$2
    local exclude=${3:-}
    local partial="$STAGING_DIR/${archive_base}.tgz.partial"
    local final="$STAGING_DIR/${archive_base}.tgz"
    local tar_log="$STAGING_DIR/${archive_base}.tar.stderr"
    local tar_status=0
    local -a args=(
        --create --gzip --preserve-permissions --numeric-owner
        --acls --xattrs --xattrs-include='*'
        --file "$partial"
    )

    [[ -n "$exclude" ]] && args+=(--exclude-from "$exclude")
    if [[ "$source" == /mnt/SDD128G ]]; then
        # Transient browser caches are neither required nor stable during backup.
        args+=(--exclude=/mnt/SDD128G/chrome/config/.cache)
        if [[ -n "$SNAPSHOT_ROOT" ]]; then
            args+=(--exclude=/mnt/SDD128G/frigate/frigate.db
                   --exclude=/mnt/SDD128G/frigate/frigate.db-wal
                   --exclude=/mnt/SDD128G/frigate/frigate.db-shm
                   --exclude=/mnt/SDD128G/frigate/frigate.db-journal)
        fi
    fi
    args+=("$source")
    if [[ "$source" == /mnt/SDD128G && -n "$SNAPSHOT_ROOT" ]]; then
        # Absolute exclusions above affect the live file only. The snapshot is
        # stored at the original restore path as a relative archive member.
        args+=(-C "$SNAPSHOT_ROOT" mnt/SDD128G/frigate/frigate.db)
    fi
    log "开始归档 $source -> $partial"
    LC_ALL=C tar "${args[@]}" 2>"$tar_log" || tar_status=$?
    cat -- "$tar_log" >&2
    if (( tar_status != 0 )); then
        if (( tar_status != 1 )) || ! tar_changed_directories_only "$tar_log"; then
            log "tar 归档失败：退出码=$tar_status；诊断信息保留在 $tar_log" >&2
            return "$tar_status"
        fi
        log "警告：归档期间有目录发生变化；请检查上面的 tar 提示：$source" >&2
    fi
    rm -- "$tar_log"
    sync -f "$partial"
    gzip -t "$partial"
    mv -- "$partial" "$final"
    sync -f "$final"
    log "归档及 gzip 校验通过：$final"
}

write_and_verify_checksums() {
    (
        cd "$STAGING_DIR"
        {
            sha256sum -- ./*.tgz
            find ./system-metadata -type f -print0 | sort -z | xargs -0 sha256sum
        } >SHA256SUMS.partial
        sync -f SHA256SUMS.partial
        mv -- SHA256SUMS.partial SHA256SUMS
        sha256sum -c SHA256SUMS
        sync -f SHA256SUMS
    )
    log "全部 SHA-256 校验通过"
}

publish_restore_document() {
    local partial="$BACKUP_ROOT/.RESTORE.md.partial-${BACKUP_ID}"
    cp --preserve=mode,timestamps "$SCRIPT_DIR/RESTORE.md" "$partial"
    sync -f "$partial"
    mv -- "$partial" "$BACKUP_ROOT/RESTORE.md"
    sync -f "$BACKUP_ROOT/RESTORE.md"
}

prune_old_backups() {
    local -a sets=()
    local set path i
    while read -r set; do
        [[ -n "$set" && -f "$BACKUP_ROOT/$set/COMPLETE" ]] && sets+=("$set")
    done < <(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
        -name "backupset-${SAFE_HOST}-????????-??????" -printf '%f\n' | sort -r)

    for ((i=KEEP_GENERATIONS; i<${#sets[@]}; i++)); do
        path="$BACKUP_ROOT/${sets[i]}"
        [[ -f "$path/COMPLETE" && ! -L "$path" ]] || continue
        log "清理旧的完整备份集：$path"
        rm -rf -- "$path"
    done

    if (( ${#sets[@]} >= KEEP_GENERATIONS )); then
        find "$BACKUP_ROOT" -maxdepth 1 -type f \
            \( -name 'Ubuntubkp-*.tgz' -o -name 'Sdd128bkp-*.tgz' \
               -o -name 'Photosbkp-*.tgz' -o -name 'wechat-*.tgz' \) \
            -print -delete
    fi

    find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d \
        -name ".partial-${SAFE_HOST}-????????-??????" -mtime +7 \
        -print -exec rm -rf -- {} +
}

main() {
    local command
    (( EUID == 0 )) || {
        log "必须以 root 身份运行" >&2
        return 1
    }

    for command in tar gzip sha256sum findmnt lsblk blkid sfdisk dpkg-query \
        dpkg apt-mark sync curl flock python3; do
        require_command "$command"
    done
    # Serialize monthly and weekly jobs, including days when both are due.
    exec 9>/run/lock/server-backup.lock
    flock 9
    validate_configuration
    [[ -r "$EXCLUDE_FILE" ]] || {
        log "排除文件不存在或不可读：$EXCLUDE_FILE" >&2
        return 1
    }

    require_exact_mount "$BACKUP_MOUNT" "$BACKUP_MOUNT_UUID"
    if [[ "$BACKUP_PROFILE" != system ]]; then
        require_exact_mount "$MEDIA_MOUNT" "$MEDIA_MOUNT_UUID"
    fi
    mkdir -p "$BACKUP_ROOT"
    require_path_on_mount "$BACKUP_ROOT" "$BACKUP_MOUNT" "$BACKUP_MOUNT_UUID"
    check_free_space
    if (( CHECK_ONLY )); then
        log "前置检查全部通过；未创建备份"
        return 0
    fi
    [[ ! -e "$STAGING_DIR" && ! -e "$FINAL_DIR" ]]
    mkdir -- "$STAGING_DIR"
    BACKUP_STARTED=1

    log "/mnt/SDD128G 当前位于 $(findmnt -rn -o SOURCE -T /mnt/SDD128G)，挂载目标为 $(findmnt -rn -o TARGET -T /mnt/SDD128G)"
    log "备份组：$BACKUP_PROFILE；保留 $KEEP_GENERATIONS 代"
    BACKUP_PHASE=metadata
    collect_metadata
    if [[ "$BACKUP_PROFILE" != media ]]; then
        BACKUP_PHASE=root-archive
        create_archive "/" "Ubuntubkp-${SAFE_HOST}" "$EXCLUDE_FILE"
        BACKUP_PHASE=frigate-snapshot
        snapshot_frigate_database
        BACKUP_PHASE=services-archive
        create_archive "/mnt/SDD128G" "Sdd128bkp-${SAFE_HOST}"
    fi
    if [[ "$BACKUP_PROFILE" != system ]]; then
        BACKUP_PHASE=photos-archive
        create_archive "/mnt/HDD14T/Pictures" "Photosbkp-${SAFE_HOST}"
        BACKUP_PHASE=wechat-archive
        create_archive "/mnt/HDD14T/wechat" "wechat-${SAFE_HOST}"
    fi
    if [[ -n "$SNAPSHOT_ROOT" ]]; then
        rm -rf -- "$SNAPSHOT_ROOT"
    fi
    BACKUP_PHASE=checksums
    write_and_verify_checksums

    BACKUP_PHASE=publish
    printf 'backup_id=%s\nprofile=%s\ncompleted_at=%s\n' \
        "$BACKUP_ID" "$BACKUP_PROFILE" "$(date --iso-8601=seconds)" >"$STAGING_DIR/COMPLETE"
    sync -f "$STAGING_DIR/COMPLETE"
    sync -f "$STAGING_DIR"
    mv -- "$STAGING_DIR" "$FINAL_DIR"
    BACKUP_PUBLISHED=1
    sync -f "$BACKUP_ROOT"
    publish_restore_document
    BACKUP_PHASE=retention
    prune_old_backups
    log "完整备份集发布成功：$FINAL_DIR"
    notify_bark "ServerBackupFinished" "${BACKUP_PROFILE}-${SET_NAME}" || \
        log "警告：备份成功，但 Bark 通知失败" >&2
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
    # Bash may otherwise resume reading a changed file after main returns.
    exit "$?"
fi
