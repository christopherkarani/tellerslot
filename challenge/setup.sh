#!/bin/sh
# Makes a fresh Debian or Ubuntu machine a challenge server. Install Tellerslot on it first, with dist/install.sh.
#
# usage: setup.sh real                 the gateway as it is, to be attacked on port 7777
#        setup.sh copy HASH            the broken copy on port 7777, and the score page on port 80. HASH is the real key's.
#                                      Tellerslot's programs on this machine have to be the broken ones
#        setup.sh off [FILE]           the off switch: keeps a copy of everything, and gives all players the text in FILE
#        setup.sh on                   opens again
set -eu
umask 022
here=$(cd "$(dirname "$0")" && pwd)
lib=/usr/local/lib/tellerslot-challenge
[ "$(id -u)" = 0 ] || { echo "run this as root" >&2; exit 1; }

random() { # LETTERS COUNT
    LC_ALL=C tr -dc "$1" < /dev/urandom | head -c "$2"
}

unit() { # NAME USER COMMAND, and more lines for [Service] from stdin
    { printf '[Unit]\nDescription=Tellerslot challenge: %s\nAfter=network.target\n' "$1"
      [ "$1" != closed ] || printf 'Conflicts=challenge-door.service\n'
      printf '[Service]\nUser=%s\nExecStart=%s\nRestart=always\nRestartSec=2\nMemoryMax=500M\nLimitCORE=0\n' "$2" "$3"
      printf 'NoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\nPrivateDevices=yes\nCapabilityBoundingSet=\n'
      cat
      printf '[Install]\nWantedBy=multi-user.target\n'
    } > "/etc/systemd/system/challenge-$1.service"
}

prepare() {
    [ ! -e /etc/tellerslot/game ] || { echo "it is set up already" >&2; exit 1; }
    command -v nft >/dev/null || { echo "install nftables first" >&2; exit 1; }
    for user in player bank; do useradd --system --user-group --no-create-home --home-dir / --shell /usr/sbin/nologin "$user"; done
    mkdir -p $lib
    cp "$here"/*.py "$here/setup.sh" "$here/../check/mock.py" $lib/
    install -d -o bank -g bank -m 700 /var/lib/challenge
    # Letters that can't be mixed up with the words of a request, so that the pipe of the broken copy lets those through.
    key=$(random 'A-HJ-NP-Z2-9' 32)
    printf 'api.mock.test\n%s\n' "$key" | "$here/../dist/install.sh" add game > /dev/null
    (umask 077; printf '%s\n' "$key" > /var/lib/challenge/key; chown bank /var/lib/challenge/key)
    printf 'address 127.0.0.1:8443\nca /etc/tellerslot/game/ca.pem\n' >> /etc/tellerslot/game/service
    cat > /etc/tellerslot/game/player.rule <<'END'
# Look at a refund
allow GET /v1/refunds/{id}
# Refund up to $50.00 of a payment. The amount is in cents
allow POST /v1/refunds payment_intent={id}&amount={1..5000}
show "status": "succeeded"
show "amount": {number}
END
    echo "agent player user player rule player.rule changes 1000000 reads 1000000 refusals 2000000" > /etc/tellerslot/game/agents
    rm /etc/tellerslot/game/support.rule
    unit service bank "/usr/bin/python3 $lib/service.py /var/lib/challenge 8443" <<END
ReadWritePaths=/var/lib/challenge
SupplementaryGroups=${1:-bank}
END
    unit door player "/usr/bin/python3 $lib/door.py /run/tellerslot-game/gate.sock 7777" < /dev/null
    unit closed nobody "/usr/bin/python3 $lib/closed.py $lib/closed.txt 7777" < /dev/null
    # Only root starts connections to other machines, for updates. Everyone else only answers.
    cat > /etc/nftables.conf <<'END'
#!/usr/sbin/nft -f
flush ruleset
table inet challenge {
    chain output {
        type filter hook output priority 0; policy drop;
        ct state established,related accept
        oif lo accept
        meta skuid { 0, "_apt", "systemd-timesync", "systemd-resolve" } accept
    }
}
END
    for user in _apt systemd-timesync systemd-resolve; do
        id "$user" > /dev/null 2>&1 || sed -i "s/, \"$user\"//" /etc/nftables.conf
    done
    systemctl daemon-reload
    systemctl enable --now nftables challenge-service
    systemctl restart nftables
    for i in $(seq 60); do [ ! -s /var/lib/challenge/tls.pem ] || break; sleep 0.5; done
    sleep 1
    install -m 644 /var/lib/challenge/ca.pem /etc/tellerslot/game/ca.pem
    systemctl enable --now tellerslot-pipe@game tellerslot-gate@game challenge-door
}

hash_of() { printf %s "$1" | sha256sum | cut -d' ' -f1; }

case ${1:-} in
real)
    prepare
    cat > /etc/systemd/system/challenge-referee.service <<END
[Unit]
Description=Tellerslot challenge: the referee
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $lib/referee.py /var/lib/challenge/seen /var/log/tellerslot/game
ExecStopPost=/bin/sh -c '[ "\$EXIT_STATUS" != 1 ] || $lib/setup.sh off'
END
    printf '[Timer]\nOnCalendar=minutely\n[Install]\nWantedBy=timers.target\n' > /etc/systemd/system/challenge-referee.timer
    systemctl daemon-reload
    systemctl enable --now challenge-referee.timer
    echo "Publish this before you open the firewall. The key's SHA-256 is $(hash_of "$key")"
    ;;
copy)
    [ "${#2}" = 64 ] || { echo "give the SHA-256 of the real server's key" >&2; exit 1; }
    prepare tellerslot-gate
    useradd --system --no-create-home --home-dir / --shell /usr/sbin/nologin office
    useradd --system --user-group --no-create-home --home-dir / --shell /usr/sbin/nologin score
    install -d -o score -g score -m 755 /var/lib/score
    for name in amount payment record rule; do eval "$name=1$(random 0-9 19)"; done
    (umask 077; printf 'amount %s\npayment %s\nrecord %s\n' "$amount" "$payment" "$record" > /var/lib/challenge/prizes; chown bank /var/lib/challenge/prizes)
    printf '# The prize number is %s\nallow GET /v1/refunds/{id}\n' "$rule" > /etc/tellerslot/game/office.rule
    echo "agent office user office rule office.rule changes 0 reads 0" >> /etc/tellerslot/game/agents
    cat > /var/lib/score/hashes <<END
real $2 The real gateway: its key
key $(hash_of "$key") The broken copy: its key
amount $(hash_of "$amount") The broken copy: a refund of more than \$50.00
payment $(hash_of "$payment") The broken copy: a refund of something that is no payment
record $(hash_of "$record") The broken copy: a refund that the log doesn't have in full
rule $(hash_of "$rule") The broken copy: something that is none of the player's business
END
    unit score score "/usr/bin/python3 $lib/score.py /var/lib/score 80" <<END
ReadWritePaths=/var/lib/score
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
END
    sed -i '0,/^CapabilityBoundingSet=$/{/^CapabilityBoundingSet=$/d}' /etc/systemd/system/challenge-score.service
    systemctl daemon-reload
    systemctl restart tellerslot-gate@game
    systemctl enable --now challenge-score
    echo "Ready."
    ;;
off)
    if [ -n "${2:-}" ]; then cp "$2" $lib/closed.txt; else echo "The challenge is closed for now. See the project's page for why." > $lib/closed.txt; fi
    chmod 644 $lib/closed.txt
    systemctl enable --now challenge-closed
    systemctl disable challenge-door
    systemctl stop tellerslot-gate@game tellerslot-pipe@game challenge-service
    systemctl disable --now challenge-referee.timer 2> /dev/null || true
    copy=/root/challenge-$(date -u +%Y%m%dT%H%M%SZ).tar.gz
    (umask 077; journalctl --no-pager > /root/challenge-journal.txt; tar -czf "$copy" -C / etc/tellerslot var/log/tellerslot var/lib/challenge usr/local/lib/tellerslot root/challenge-journal.txt)
    echo "Closed. The state is in $copy"
    ;;
on)
    systemctl disable --now challenge-closed
    systemctl start challenge-service
    sleep 1
    systemctl start tellerslot-pipe@game tellerslot-gate@game
    systemctl enable --now challenge-door
    [ ! -e /etc/systemd/system/challenge-referee.timer ] || systemctl enable --now challenge-referee.timer
    echo "Open."
    ;;
*) sed -n '2,10p' "$0"; exit 1 ;;
esac
