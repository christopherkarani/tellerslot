#!/bin/sh
# Installs Tellerslot as README.md says and tries it, with a stand-in for the service.
# Only for a machine that you can throw away, with systemd and python3 and openssl. It changes the machine.
#
# usage: installed.sh DIST   (as root)
set -eu
umask 022
dist=$1
here=$(cd "$(dirname "$0")" && pwd)
etc=/etc/tellerslot/stripe

same() { # what it is, what it should be, about what
    [ "$1" = "$2" ] || { echo "FAILED: $3"; echo "  got  $1"; echo "  want $2"; journalctl -n 20 --no-pager; exit 1; }
    echo "ok   $3"
}
cat > /opt/ask.py <<'END'
import socket, sys
s = socket.socket(socket.AF_UNIX); s.connect("/run/tellerslot-stripe/gate.sock")
s.sendall(sys.argv[1].encode() + b"\n"); print(s.recv(9999).decode().split("\n")[0])
END
ask() { runuser -u support -- python3 /opt/ask.py "$1"; }
refund() { ask "POST /v1/refunds payment_intent=pi_3ABC&amount=$1"; }
ready() { for _ in $(seq 60); do [ -S /run/tellerslot-stripe/gate.sock ] && [ -S /run/tellerslot-pipe-stripe/pipe.sock ] && break; sleep 0.25; done; sleep 0.5; }

useradd --create-home support
# The stand-in, as a user of its own.
useradd --system mock
install -d -o mock /opt/mock
cp "$here/mock.py" /opt/mock.py
echo first_key_1234567890 > /opt/mock/key
systemd-run -q --unit mock --uid mock python3 /opt/mock.py /opt/mock 8443
for _ in $(seq 100); do [ -s /opt/mock/tls.pem ] && break; sleep 0.25; done; sleep 1

"$dist/install.sh" > /dev/null
printf 'api.mock.test\nwrong key 1234567890\n' | "$dist/install.sh" add stripe > /dev/null 2>&1 && same took "refused it" "a key with spaces"
printf 'api.mock.test\nfirst_key_1234567890\n' | "$dist/install.sh" add stripe > /dev/null
install -m 644 /opt/mock/ca.pem $etc/ca.pem
printf 'address 127.0.0.1:8443\nca %s/ca.pem\n' $etc >> $etc/service
same "$(tellerslot-gate check $etc | grep -c "no agents yet\\|what the files say")" 2 "no agents yet"
sed -i 's/^#agent/agent/' $etc/agents
same "$(tellerslot-gate check $etc | head -1 | cut -d, -f1)" "support-bot is user $(id -u support)" "the agent, by check"
tellerslot-gate check $etc/support.rule > /dev/null
systemctl enable -q --now tellerslot-pipe@stripe tellerslot-gate@stripe
ready
same "$(refund 500)" "status 200" "a refund"
same "$(refund 5001)" "refused" "one over the limit"
same "$(cut -d' ' -f4 /var/log/tellerslot/stripe/*.support-bot.log | tr '\n' ' ')" "allowed done refused " "the log has both"
for file in $etc/key $etc/service /var/log/tellerslot/stripe/*.log; do
    same "$(runuser -u support -- cat "$file" 2>&1 | grep -c "Permission denied")" 1 "the agent can't read $file"
done
same "$(runuser -u support -- sh -c "echo >> $etc/support.rule; echo >> $etc/agents" 2>&1 | grep -ci "permission denied\|cannot create")" 2 "or change its rule or limits"

old=$(systemctl show -p MainPID --value tellerslot-gate@stripe)
"$dist/install.sh" > /dev/null
ready
[ "$old" != "$(systemctl show -p MainPID --value tellerslot-gate@stripe)" ]
same "$(readlink "/proc/$(systemctl show -p MainPID --value tellerslot-pipe@stripe)/exe")" /usr/local/lib/tellerslot/tellerslot-pipe "installing again restarts what runs"
same "$(refund 501)" "status 200" "and it works"

echo second_key_1234567890 > /opt/mock/key
same "$(refund 502)" "status 401" "a key that the service no longer takes"
echo second_key_1234567890 | "$dist/install.sh" key stripe > /dev/null
ready
same "$(refund 503)" "status 200" "a changed key"

# In a network namespace of its own, an agent sees nothing of the pipe's connections, and still reaches the gate.
seen='import socket; print(len(open("/proc/net/tcp").readlines()) - 1)'
same "$(unshare -n runuser -u support -- python3 -c "$seen")" 0 "an agent in a network namespace of its own sees no connections"
same "$(unshare -n runuser -u support -- python3 /opt/ask.py "POST /v1/refunds payment_intent=pi_3ABC&amount=5")" "status 200" "and can use the gate"
folder=$(stat -c %i /run/tellerslot-stripe)
systemctl restart tellerslot-gate@stripe; ready
same "$(stat -c %i /run/tellerslot-stripe)" "$folder" "a restart keeps the gate's folder, which a container may share"

usermod -aG tellerslot-pipe support
same "$(tellerslot-gate check $etc 2>&1 | grep -c "in the group tellerslot-pipe")" 1 "check refuses an agent in the pipe's group"
gpasswd -d support tellerslot-pipe > /dev/null
groupadd -f sudo; usermod -aG sudo support
same "$(tellerslot-gate check $etc 2>&1 | grep -c "WARNING.*sudo")" 1 "and warns of one in the group sudo"
gpasswd -d support sudo > /dev/null
same "$("$dist/install.sh" key stripe/ 2>&1)" "there is no service stripe/" "a name with a slash"

chmod 600 $etc/support.rule
same "$(tellerslot-gate check $etc | grep -c "PROBLEM.*support.rule.*denied")" 1 "check finds a rule that the gate can't read"
chmod 644 $etc/support.rule

kill -SEGV "$(systemctl show -p MainPID --value tellerslot-pipe@stripe)"
kill -SEGV "$(systemctl show -p MainPID --value tellerslot-gate@stripe)"
sleep 3; ready
same "$(refund 504)" "status 200" "both come back after a crash"
same "$(find /var/lib/systemd/coredump / -maxdepth 1 -name 'core*' -type f 2>/dev/null)" "" "with no crash dump"

cp "$dist/tellerslot-pipe" /opt/kept
printf '#!/bin/sh\nexit 1\n' > "$dist/tellerslot-pipe"
sums=$(cat "$dist/SHA256SUMS")
(cd "$dist" && sha256sum tellerslot-core tellerslot-gate tellerslot-pipe tellerslot-mcp > SHA256SUMS)
"$dist/install.sh" > /dev/null 2>&1 && same installed "refused" "a program that doesn't run here"
echo "$sums" > "$dist/SHA256SUMS"
"$dist/install.sh" > /dev/null 2>&1 && same installed "refused" "a program that was changed"
cp /opt/kept "$dist/tellerslot-pipe"
same "$(refund 505)" "status 200" "programs that don't run or were changed aren't installed"

"$dist/install.sh" remove stripe > /dev/null 2>&1
same "$(ls -d $etc 2>/dev/null || true; ls /var/log/tellerslot/stripe | wc -l)" 1 "remove deletes the settings and the key, and keeps the log"
echo "all ok"
