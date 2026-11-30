<?php
// 31-oct (A20/B75): el JunitXmlLogger que Pest 3.x/4.x pone en lugar del de PHPUnit marca preparationFailed cuando un
// beforeEach/setUp lanza y nunca lo limpia: desde ese test no escribe ningún <testcase> más. PHPUnit 11.5 lo limpia en
// testPreparationStarted; se hace lo mismo. Idempotente; si el archivo cambió de forma, solo avisa.
$f = $argv[1] ?? '/var/www/vendor/pestphp/pest/overrides/Logging/JUnit/JunitXmlLogger.php';
if (!is_file($f)) exit(0);
$s = file_get_contents($f);
if (str_contains($s, 'fcfix-prepfailed')) exit(0);
$n = preg_replace('/(public function testPreparationStarted\(PreparationStarted \$event\): void\s*\{\s*\$this->createTestCase\(\$event\);)/',
    "$1\n        \$this->preparationFailed = false; // fcfix-prepfailed", $s, 1, $c);
if ($c !== 1) { fwrite(STDERR, "[fctest] no pude parchear el logger JUnit de Pest ($f)\n"); exit(0); }
file_put_contents("$f.fcfix", $n); chmod("$f.fcfix", fileperms($f) & 0777); rename("$f.fcfix", $f);   // atómico
