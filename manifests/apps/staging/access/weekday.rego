package staging

default allow := false

# Dubai UTC+04:00 with no daylight saving. Closing boundary is exclusive.
public_at(ns) if {
    time.weekday(ns) in {"Monday","Tuesday","Wednesday","Thursday","Friday"}
    hour := time.clock(ns)[0]
    hour >= 4
    hour < 16
}

allow if public_at(time.now_ns())

# Only Envoy's PROXY-protocol source address, never client-supplied headers.
allow if {
    some socket in {"socketAddress", "socket_address"}
    ip := input.attributes.source.address[socket].address
    some network in team
    net.cidr_contains(network, ip)
}

# Mirror team-ip-allowlist.yaml for after-hours access.
team := {
    "36.255.34.0/24",
    "202.47.44.0/22",
    "182.190.0.0/16",
    "45.119.30.221/32",
    "45.127.45.0/24",
    "63.32.210.200/32",
    "46.137.133.46/32",
    "52.16.68.24/32",
    "10.0.0.0/8",
}
