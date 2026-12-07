#!/usr/bin/env bash
set -euo pipefail

# 沙箱容器 SSH 启动入口：
# 1) 把外部注入的公钥写入 root 的 authorized_keys（支持环境变量或挂载文件）
# 2) 把 CANN / Ascend / TileLang / jemalloc 关键环境变量写入 /etc/profile.d 和 sshd environment，
#    确保 Polar 通过非交互 ssh 执行命令时能拿到完整算子编译与运行环境
# 3) 前台启动 sshd，供 Polar 通过 ssh + pem 登录并建立反向端口转发隧道

SSH_USER="${SSH_USER:-root}"
SSH_PORT="${SSH_PORT:-22}"
SSH_HOME="$(getent passwd "${SSH_USER}" | cut -d: -f6)"
SSH_DIR="${SSH_HOME}/.ssh"
AUTH_KEYS_FILE="${SSH_DIR}/authorized_keys"

mkdir -p /var/run/sshd "${SSH_DIR}"
chmod 700 "${SSH_DIR}"

# 写入授权公钥（允许通过环境变量 SSH_AUTHORIZED_KEYS 或文件 SSH_AUTHORIZED_KEYS_FILE 注入）
keys_loaded=0
if [ -n "${SSH_AUTHORIZED_KEYS:-}" ]; then
    printf '%s\n' "${SSH_AUTHORIZED_KEYS}" > "${AUTH_KEYS_FILE}"
    keys_loaded=1
fi
if [ -n "${SSH_AUTHORIZED_KEYS_FILE:-}" ] && [ -f "${SSH_AUTHORIZED_KEYS_FILE}" ]; then
    if [ "${keys_loaded}" -eq 1 ]; then
        cat "${SSH_AUTHORIZED_KEYS_FILE}" >> "${AUTH_KEYS_FILE}"
    else
        cp "${SSH_AUTHORIZED_KEYS_FILE}" "${AUTH_KEYS_FILE}"
        keys_loaded=1
    fi
elif [ "${keys_loaded}" -eq 0 ] && [ -f /run/secrets/ssh_authorized_keys ]; then
    cp /run/secrets/ssh_authorized_keys "${AUTH_KEYS_FILE}"
    keys_loaded=1
fi

if [ -f "${AUTH_KEYS_FILE}" ]; then
    chmod 600 "${AUTH_KEYS_FILE}"
    chown -R "${SSH_USER}:${SSH_USER}" "${SSH_DIR}"
fi

# 首次启动时补齐 host keys
ssh-keygen -A >/dev/null 2>&1 || true

# 将容器启动时的关键运行时环境变量导出到非交互 SSH 会话
env_export_file="/etc/profile.d/99-ascend-sandbox-env.sh"
ssh_env_file="${SSH_DIR}/environment"
: > "${env_export_file}"
: > "${ssh_env_file}"
for var in \
    PATH \
    LD_LIBRARY_PATH \
    LD_PRELOAD \
    PYTHONPATH \
    ASCEND_TOOLKIT_HOME \
    ASCEND_OPP_PATH \
    ASCEND_AICPU_PATH \
    ASCEND_HOME_PATH \
    ASCEND_RT_VISIBLE_DEVICES \
    ACL_OP_INIT_MODE \
    NO_PROXY \
    no_proxy; do
    val="${!var-}"
    if [ -n "${val}" ]; then
        printf 'export %s=%q\n' "${var}" "${val}" >> "${env_export_file}"
        printf '%s=%s\n' "${var}" "${val}" >> "${ssh_env_file}"
    fi
done
chmod 644 "${env_export_file}"
chmod 600 "${ssh_env_file}"
chown "${SSH_USER}:${SSH_USER}" "${ssh_env_file}"

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

exec /usr/sbin/sshd -D -e -p "${SSH_PORT}"
