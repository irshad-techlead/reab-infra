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
