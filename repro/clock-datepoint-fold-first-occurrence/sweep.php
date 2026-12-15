<?php
require $argv[2].'/vendor/autoload.php'; require $argv[1]; use Symfony\Component\Clock\DatePoint;
$bad=$n=0; foreach (DateTimeZone::listIdentifiers() as $id) { $tz=new DateTimeZone($id); $prev=null;
 foreach ($tz->getTransitions(1420070400,1924991999) as $tr) { $p=$prev; $prev=$tr; if(!$p) continue; $d=abs($p['offset']-$tr['offset']);
  foreach([-$d,-intdiv($d,2),-1,0,1,intdiv($d,2),$d-1,$d] as $o){ $n++; $r=(new DateTimeImmutable('@'.($tr['ts']+$o)))->modify('+123456 usec');
   $x=new DatePoint('now',$tz,$r); if($x!=$r||$x->format('e u')!==$id.' 123456') $bad++; }}}
echo PHP_VERSION," $argv[1]: $bad wrong of $n\n";
foreach(['12026-11-01','9999-11-07'] as $y) foreach ([5,6] as $h) { try { $r=(new DateTimeImmutable('2026-11-01 00:00 UTC'))->setDate(...array_map(intval(...),explode('-',$y)))->setTime($h,30); $x=new DatePoint('now',new DateTimeZone('America/New_York'),$r); echo $y,' ',$h,' ',$x==$r?'ok':'off ',$x->getTimestamp()-$r->getTimestamp(),"\n"; } catch(Throwable $e){ echo get_class($e),' ',$e->getMessage(),"\n";} }
