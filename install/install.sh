#!/bin/sh
# Installs Tellerslot on a Linux machine with systemd, and sets up one service.
#
# usage: ./install.sh              puts the programs, users and units in place, or replaces them with newer ones
#        ./install.sh add NAME     sets up a service: asks for its host and key, and writes examples to edit
#        ./install.sh key NAME     changes a service's key
#        ./install.sh remove NAME  stops a service, and deletes its key and settings. Its log stays
set -eu
umask 022
[ "$(id -u)" = 0 ] || { echo "run this as root" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)

programs() {
    [ "$(uname -m)" = x86_64 ] || { echo "only x86-64 Linux works for now" >&2; exit 1; }
    (cd "$here" && sha256sum --quiet -c SHA256SUMS)
    # Try them first, so that a machine where they don't work is left as it is.
    for name in gate pipe mcp; do
        ("$here/tellerslot-$name" 2>&1 || true) | grep -q "^usage\|: usage" || {
            echo "tellerslot-$name doesn't run on this machine. Build it here, or on a machine whose Linux isn't newer:" >&2
            "$here/tellerslot-$name" >&2 || true
            exit 1
        }
    done
    "$here/tellerslot-core" </dev/null 3</dev/null 4>/dev/null 5</dev/null 6>/dev/null >/dev/null || {
        echo "tellerslot-core doesn't run on this machine. It needs a processor with AVX2" >&2; exit 1
    }
    for user in tellerslot-pipe tellerslot-gate; do
        id "$user" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir / --shell /usr/sbin/nologin "$user"
    done
    install -d -m 755 /usr/local/lib/tellerslot /etc/tellerslot
    for name in core gate pipe mcp; do
        install -m 755 "$here/tellerslot-$name" "/usr/local/lib/tellerslot/tellerslot-$name.new"
        mv "/usr/local/lib/tellerslot/tellerslot-$name.new" "/usr/local/lib/tellerslot/tellerslot-$name"
    done
    ln -sf /usr/local/lib/tellerslot/tellerslot-gate /usr/local/bin/tellerslot-gate
    ln -sf /usr/local/lib/tellerslot/tellerslot-mcp /usr/local/bin/tellerslot-mcp
    install -m 644 "$here/tellerslot-pipe@.service" "$here/tellerslot-gate@.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl try-restart 'tellerslot-pipe@*' 'tellerslot-gate@*'
    echo "Installed. Services that were running use it now. To set up a new one: $0 add NAME"
}

# Asks for a key, and puts it in the folder.
ask_key() {
    printf 'Its secret key (it will not be shown): '
    if [ -t 0 ]; then
        trap 'stty echo; exit 130' INT TERM HUP
        stty -echo
    fi
    read -r key || true
    if [ -t 0 ]; then
        stty echo
        trap - INT TERM HUP
        echo
    fi
    case $key in *[![:graph:]]*) echo "a key has no spaces" >&2; exit 1 ;; esac
    [ "${#key}" -ge 16 ] && [ "${#key}" -le 4096 ] || { echo "a key has 16 to 4096 letters" >&2; exit 1; }
    mkdir -p "$1"
    (umask 077; printf '%s\n' "$key" > "$1/key.new")
    chown tellerslot-pipe:tellerslot-pipe "$1/key.new"
    mv "$1/key.new" "$1/key"
}

add() {
    name=$1
    id tellerslot-pipe >/dev/null 2>&1 || { echo "run $0 by itself first" >&2; exit 1; }
    case $name in "" | *[!a-z0-9]*) echo "a service's name has only a-z and 0-9" >&2; exit 1 ;; esac
    folder=/etc/tellerslot/$name
    [ ! -e "$folder" ] || { echo "$folder is there already. Edit it, or remove it first" >&2; exit 1; }
    printf 'Host of the service, such as api.stripe.com: '
    read -r host
    case $host in "" | *[!a-zA-Z0-9.-]*) echo "a host has only letters, digits, full stops and dashes, with no https:// before it" >&2; exit 1 ;; esac
    ask_key "$folder"
    cat > "$folder/service" <<END
# Where requests go. The key is in the file next to this one.
host $host
# More headers for each request. {key} stands for the key. Without a line that has it, the key is sent
# as "Authorization: Bearer {key}". For a service that wants it elsewhere, write: header x-api-key: {key}
# Agents can't read this file. Restart tellerslot-pipe@$name after a change.
#header Stripe-Version: 2026-11-30
END
    chown root:tellerslot-pipe "$folder/service"
    chmod 640 "$folder/service"
    cat > "$folder/agents" <<END
# One line for each agent. Each needs a Linux user of its own. The numbers are its limits for a day (UTC):
# requests that change something, and requests that only read. Restart tellerslot-gate@$name after a change.
#agent support-bot user support rule support.rule changes 20 reads 1000
END
    cat > "$folder/support.rule" <<END
# Every line that starts with "allow" lets one kind of request through. The comment above it is what
# the agent reads. Changes hold from the next request on. See RULE.md.

# Look at a refund
allow GET /v1/refunds/{id}
# Refund up to \$50.00 of a payment. The amount is in cents
allow POST /v1/refunds payment_intent={id}&amount={1..5000}

# What the agent may see of a reply: the status, these words, and this number.
show "status": "succeeded"
show "amount": {number}
END
    echo "Now edit $folder/agents and $folder/support.rule, and check them with:"
    echo "    tellerslot-gate check $folder/support.rule"
    echo "    tellerslot-gate check $folder"
    echo "Then start it:"
    echo "    systemctl enable --now tellerslot-pipe@$name tellerslot-gate@$name"
}

known() {
    case $1 in *[!a-z0-9]*) echo "there is no service $1" >&2; exit 1 ;; esac
    folder=/etc/tellerslot/$1
    [ -n "$1" ] && [ -f "$folder/service" ] || { echo "there is no service $1" >&2; exit 1; }
}

change_key() {
    known "$1"
    ask_key "$folder"
    systemctl try-restart "tellerslot-pipe@$1"
    echo "Changed."
}

remove() {
    name=$1
    folder=/etc/tellerslot/$name
    [ -n "$name" ] && [ -d "$folder" ] || { echo "there is no service $name" >&2; exit 1; }
    systemctl disable --now "tellerslot-gate@$name" "tellerslot-pipe@$name"
    rm -r "$folder"
    echo "Removed. The log is still in /var/log/tellerslot/$name"
}

case ${1:-} in
"") programs ;;
add) add "${2:-}" ;;
key) change_key "${2:-}" ;;
remove) remove "${2:-}" ;;
*) sed -n '2,8p' "$0"; exit 1 ;;
esac
