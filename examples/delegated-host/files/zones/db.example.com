$ORIGIN example.com.
$TTL 300
@   IN SOA ns1.example.com. hostmaster.example.com. (
        2026010101  ; serial, increment on every parent edit
        3600        ; refresh
        900         ; retry
        1209600     ; expire
        300 )       ; negative cache TTL
@   IN NS  ns1.example.com.
@   IN NS  ns2.example.com.
ns1 IN A   192.0.2.53
ns2 IN A   192.0.2.54

toto IN A  1.1.1.1

; Delegate titi and everything below it to the child zone.
titi IN NS ns1.example.com.
titi IN NS ns2.example.com.
