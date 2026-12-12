<?php
// A takes GET_LOCK, is destroyed (client disconnect), B immediately tries GET_LOCK(name, 0).
$n = (int) ($argv[1] ?? 2000);
$fail = 0;
$dsn = 'mysql:host=127.0.0.1;port=13344';
for ($i = 0; $i < $n; ++$i) {
    $a = new PDO($dsn, 'root', 'root');
    $a->query("SELECT GET_LOCK('probe', 0)")->fetchColumn();
    $a = null;
    $b = new PDO($dsn, 'root', 'root');
    if ('1' !== (string) $b->query("SELECT GET_LOCK('probe', 0)")->fetchColumn()) {
        ++$fail;
    }
    $b->query("DO RELEASE_LOCK('probe')");
    $b = null;
}
echo "conflicts: $fail / $n\n";
