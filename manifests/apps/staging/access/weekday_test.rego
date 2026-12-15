package staging

test_boundaries if {
    every i, name in ["14","15","16","17","18","19","20"] {
        every clock, expected in {"03:59:59":false,"04:00:00":true,"15:59:59":true,"16:00:00":false} {
            instant := time.parse_rfc3339_ns(sprintf("2026-12-%sT%sZ", [name,clock]))
            actual := allow with time.now_ns as instant with input as {"attributes":{"request":{"http":{"headers":{"x-forwarded-for":"10.0.0.1"}}}}}
            actual == want(expected,i)
        }
    }
}
test_team if {
    count(team) == 9
    allow with time.now_ns as 0 with input as {"attributes":{"source":{"address":{"socketAddress":{"address":"10.5.4.3"}}}}}
}
want(expected,i) := expected if i < 5 else := false

test_development_after_hours if {
    every socket in {"socketAddress", "socket_address"} {
        every host in {"stg.reab.com", "stg.reab.com:443", "stg-api.reab.com", "stg-api.reab.com:443"} {
            allow with time.now_ns as 0 with input as {"attributes": {
                "source": {"address": {socket: {"address": "5.194.225.48"}}},
                "request": {"http": {"host": host}}
            }}
        }
    }
}

test_development_boundaries if {
    every pair in [
        ["stg-admin.reab.com","5.194.225.48"],
        ["stg-api.reab.com:80","5.194.225.48"],
        ["stg-api.reab.com.example.org","5.194.225.48"],
        ["stg-api.reab.com","5.194.225.49"],
        ["stg-api.reab.com","5.194.225.47"],
        ["stg.reab.com","5.194.225.49"],
        ["stg.reab.com","5.194.225.47"],
    ] {
        actual := allow with time.now_ns as 0 with input as {"attributes": {
            "source": {"address": {"socketAddress": {"address": pair[1]}}},
            "request": {"http": {"host": pair[0], "headers": {"x-forwarded-for": "5.194.225.48"}}}
        }}
        actual == false
    }
}
