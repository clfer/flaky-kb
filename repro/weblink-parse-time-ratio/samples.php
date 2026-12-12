<?php
// usage: php samples.php <worktree> <rounds>: prints per-sample times (us) of 16 x small and 1 x big, interleaved
require $argv[1].'/vendor/autoload.php';
use Symfony\Component\WebLink\HttpHeaderParser;

$rounds = (int) ($argv[2] ?? 10);
$parser = new HttpHeaderParser();
$time = static function (string $header, int $times) use ($parser): int {
    $start = hrtime(true);
    for ($i = 0; $i < $times; ++$i) {
        $parser->parse($header);
    }
    return hrtime(true) - $start;
};
$parameters = static fn (int $count) => '<>'.implode('', array_map(static fn ($i) => ';p'.$i, range(1, $count)));
$sets = [
    'links' => [str_repeat('<>', 1250), str_repeat('<>', 20000)],
    'parameters' => [$parameters(250), $parameters(4000)],
];
foreach ($sets as $name => [$small, $big]) {
    $parser->parse($big);
    $a = $b = [];
    for ($k = 0; $k < $rounds; ++$k) {
        $a[] = intdiv($time($small, 16), 1000);
        $b[] = intdiv($time($big, 1), 1000);
    }
    echo $name, "\n  16x small: ", implode(' ', $a), "\n  1x big:    ", implode(' ', $b), "\n";
}
