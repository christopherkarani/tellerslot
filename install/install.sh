#!/bin/sh
# Installs Tellerslot on a Linux machine with systemd, and sets up one service.
#
# usage: ./install.sh              puts the programs, users and units in place
#        ./install.sh add NAME     sets up a service: asks for its host and key, and writes examples to edit
#        ./install.sh remove NAME  stops a service, and deletes its key and settings. Its log stays
set -eu
umask 022
[ "$(id -u)" = 0 ] || { echo "run this as root" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)

programs() {
    [ "$(uname -m)" = x86_64 ] || { echo "only x86-64 Linux works for now" >&2; exit 1; }
    (cd "$here" && sha256sum --quiet -c SHA256SUMS)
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
    echo "Installed. Next: ./install.sh add NAME"
}

add() {
    name=$1
    case $name in "" | *[!a-z0-9]*) echo "a service's name has only a-z and 0-9" >&2; exit 1 ;; esac
    folder=/etc/tellerslot/$name
    [ ! -e "$folder" ] || { echo "$folder is there already. Edit it, or remove it first" >&2; exit 1; }
    printf 'Host of the service, such as api.stripe.com: '
    read -r host
    printf 'Its secret key (it will not be shown): '
    [ ! -t 0 ] || stty -echo
    read -r key
    [ ! -t 0 ] || { stty echo; echo; }
    [ "${#key}" -ge 16 ] || { echo "a key has at least 16 letters" >&2; exit 1; }
    install -d -m 755 "$folder"
    (umask 077; printf '%s\n' "$key" > "$folder/key")
    chown tellerslot-pipe:tellerslot-pipe "$folder/key"
    cat > "$folder/service" <<END
# Where requests go. The key is in the file next to this one.
host $host
# More headers for each request. {key} stands for the key. Without a line that has it, the key is sent
# as "Authorization: Bearer {key}".
#header Stripe-Version: 2026-11-30
END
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
    echo "Now edit $folder/agents and $folder/support.rule, and check the rule with:"
    echo "    tellerslot-gate check $folder/support.rule"
    echo "Then start it:"
    echo "    systemctl enable --now tellerslot-pipe@$name tellerslot-gate@$name"
}

remove() {
    name=$1
    folder=/etc/tellerslot/$name
    [ -n "$name" ] && [ -f "$folder/service" ] || { echo "there is no service $name" >&2; exit 1; }
    systemctl disable --now "tellerslot-gate@$name" "tellerslot-pipe@$name"
    rm -r "$folder"
    echo "Removed. The log is still in /var/log/tellerslot/$name"
}

case ${1:-} in
"") programs ;;
add) add "${2:-}" ;;
remove) remove "${2:-}" ;;
*) sed -n '2,7p' "$0"; exit 1 ;;
esac
