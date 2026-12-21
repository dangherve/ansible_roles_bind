$ORIGIN titi.example.com.
$TTL 300
@   IN SOA ns1.example.com. hostmaster.example.com. (
        1           ; initial serial, then maintained by BIND
        3600        ; refresh
        900         ; retry
        1209600     ; expire
        300 )       ; negative cache TTL
@   IN NS  ns1.example.com.
@   IN NS  ns2.example.com.

; @ is titi.example.com. This address can change through signed updates.
@   IN A   2.2.2.2
