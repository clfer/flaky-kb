# Unattributed jobs - resolution attempts

Order: stored tail -> check-run annotations -> full log (signed URL / gh) -> none. Signed query strings are never stored.

| job | branch | job name | run | source | log host | fetch | extracted lines |
|---|---|---|---|---|---|---|---|
| 102290019685 | 13.x | PHP 8.3 - PHPUnit 11.5.50 - prefer-stable - Windows | [34295142861](https://github.com/laravel/framework/actions/runs/34295142861) | **annotations** | - | gh api --allow-escape-sequences repos/laravel/framework/actions/jobs/102290019685/logs failed: gh: Server Error (HTTP 410) | failure: The process 'C:\Program Files\PowerShell\7\pwsh.exe' failed with exit code 1 |
| 102858600557 | 13.x | PHP 8.3 - PHPUnit 12.5.8 - prefer-lowest | [34473480041](https://github.com/laravel/framework/actions/runs/34473480041) | **annotations** | - | gh api --allow-escape-sequences repos/laravel/framework/actions/jobs/102858600557/logs failed: gh: Server Error (HTTP 410) | failure: One or more containers failed to start.<br>failure: Failed to initialize container mysql:9.7 |
| 103754947041 | master | Source Code | [34768974752](https://github.com/laravel/framework/actions/runs/34768974752) | **full log** | - | gh api ok |  |
| 104003566618 | master | Source Code | [34852463543](https://github.com/laravel/framework/actions/runs/34852463543) | **full log** | - | gh api ok |  |
| 104023431573 | 13.x | Beanstalkd Driver (pda/pheanstalk:^7) | [34858274032](https://github.com/laravel/framework/actions/runs/34858274032) | **full log** | - | gh api ok |  |
| 104876550330 | 13.x | PHP 8.3 - PHPUnit 11.5.50 - prefer-lowest | [35120436054](https://github.com/laravel/framework/actions/runs/35120436054) | **full log** | - | gh api ok |  |
| 107207513979 | 13.x | Types | [35868911202](https://github.com/laravel/framework/actions/runs/35868911202) | **full log** | - | gh api ok |  |
| 107224398536 | 13.x | Types | [35873802631](https://github.com/laravel/framework/actions/runs/35873802631) | **full log** | - | gh api ok |  |
| 107224717654 | 13.x | Types | [35873894790](https://github.com/laravel/framework/actions/runs/35873894790) | **full log** | - | gh api ok |  |
| 107225344471 | 13.x | Types | [35874079511](https://github.com/laravel/framework/actions/runs/35874079511) | **full log** | - | gh api ok |  |
| 107226265757 | 13.x | Types | [35874347079](https://github.com/laravel/framework/actions/runs/35874347079) | **full log** | - | gh api ok |  |
| 107781782579 | 13.x | Types | [36043675383](https://github.com/laravel/framework/actions/runs/36043675383) | **full log** | - | gh api ok |  |
| 107784408014 | 13.x | Types | [36044452520](https://github.com/laravel/framework/actions/runs/36044452520) | **full log** | - | gh api ok |  |
| 107784917571 | 13.x | Types | [36044604941](https://github.com/laravel/framework/actions/runs/36044604941) | **full log** | - | gh api ok |  |
| 107794496791 | master | PHP 8.4 - PHPUnit 11.5.50 - prefer-lowest | [36047481235](https://github.com/laravel/framework/actions/runs/36047481235) | **full log** | - | gh api ok | PHP Fatal error:  Declaration of Orchestra\Testbench\Exceptions\Handler::report(Throwable $e, array $context = []) must be compatible with Illuminate\Foundation\Exceptions\Handler::report(Throwable $e, array $context = [<br>PHP Fatal error:  Uncaught ReflectionException: Class "Orchestra\Testbench\Exceptions\Handler" does not exist in /home/runner/work/framework/framework/src/Illuminate/Container/Container.php:1147 |
| 107794716847 | master | PHP 8.4 - PHPUnit 11.5.50 - prefer-lowest | [36047542869](https://github.com/laravel/framework/actions/runs/36047542869) | **full log** | - | gh api ok | PHP Fatal error:  Declaration of Orchestra\Testbench\Exceptions\Handler::report(Throwable $e, array $context = []) must be compatible with Illuminate\Foundation\Exceptions\Handler::report(Throwable $e, array $context = [<br>PHP Fatal error:  Uncaught ReflectionException: Class "Orchestra\Testbench\Exceptions\Handler" does not exist in /home/runner/work/framework/framework/src/Illuminate/Container/Container.php:1147 |
| 108081208057 | 13.x | Facade DocBlocks | [36138168526](https://github.com/laravel/framework/actions/runs/36138168526) | **full log** | - | gh api ok |  |
| 116480743826 | 13.x | MySQL 9.7 | [38752072389](https://github.com/laravel/framework/actions/runs/38752072389) | **full log** | - | gh api ok |  |
| 116480744691 | 13.x | Redis:7.0 unit testing | [38752072673](https://github.com/laravel/framework/actions/runs/38752072673) | **full log** | - | gh api ok |  |
| 116480745272 | 13.x | PHP 8.4 - PHPUnit 11.5.50 - prefer-stable - Windows | [38752072774](https://github.com/laravel/framework/actions/runs/38752072774) | **full log** | - | gh api ok |  |
| 116480745352 | 13.x | PHP 8.4 - PHPUnit 11.5.50 - prefer-stable | [38752072774](https://github.com/laravel/framework/actions/runs/38752072774) | **full log** | - | gh api ok |  |
| 116480926129 | 13.x | Redis:8.0 (phpredis) Driver | [38752125705](https://github.com/laravel/framework/actions/runs/38752125705) | **full log** | - | gh api ok |  |
| 116480927018 | 13.x | PHP 8.3 - PHPUnit 12.5.8 - prefer-stable | [38752125474](https://github.com/laravel/framework/actions/runs/38752125474) | **full log** | - | gh api ok |  |
| 116480927027 | 13.x | PHP 8.3 - PHPUnit 12.5.8 - prefer-stable - Windows | [38752125474](https://github.com/laravel/framework/actions/runs/38752125474) | **full log** | - | gh api ok |  |
| 116480927299 | 13.x | Beanstalkd Driver (pda/pheanstalk:^8) | [38752125792](https://github.com/laravel/framework/actions/runs/38752125792) | **full log** | - | gh api ok |  |
| 116481184926 | 13.x | MariaDB 11.8 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481185318 | 13.x | PostgreSQL 18 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481185336 | 13.x | SQL Server 2022 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481185400 | 13.x | SQL Server 2019 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481185401 | 13.x | MySQL 8.4 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481185583 | 13.x | PostgreSQL 14 | [38752198436](https://github.com/laravel/framework/actions/runs/38752198436) | **full log** | - | gh api ok |  |
| 116481186283 | 13.x | Beanstalkd Driver (pda/pheanstalk:^7) | [38752198871](https://github.com/laravel/framework/actions/runs/38752198871) | **full log** | - | gh api ok |  |
| 116481187101 | 13.x | Redis:8.0 (predis) Driver | [38752199233](https://github.com/laravel/framework/actions/runs/38752199233) | **full log** | - | gh api ok |  |
| 116481187422 | 13.x | Redis Cluster (predis) Driver | [38752199233](https://github.com/laravel/framework/actions/runs/38752199233) | **full log** | - | gh api ok |  |
| 116481187573 | 13.x | Redis:7.0 unit testing | [38752199233](https://github.com/laravel/framework/actions/runs/38752199233) | **full log** | - | gh api ok |  |
| 116481188122 | 13.x | PHP 8.3 - PHPUnit 11.5.50 - prefer-stable | [38752199350](https://github.com/laravel/framework/actions/runs/38752199350) | **full log** | - | gh api ok |  |
| 116481188276 | 13.x | PHP 8.4 - PHPUnit 11.5.50 - prefer-stable - Windows | [38752199350](https://github.com/laravel/framework/actions/runs/38752199350) | **full log** | - | gh api ok |  |
| 116481189274 | 13.x | Facade DocBlocks | [38752198904](https://github.com/laravel/framework/actions/runs/38752198904) | **full log** | - | gh api ok |  |
| 116482125159 | 13.x | MySQL 5.7 | [38752468014](https://github.com/laravel/framework/actions/runs/38752468014) | **full log** | - | gh api ok |  |
| 116482125174 | 13.x | PostgreSQL 14 | [38752468014](https://github.com/laravel/framework/actions/runs/38752468014) | **full log** | - | gh api ok |  |
| 116482125264 | 13.x | PHP 8.4 - PHPUnit 13.0.3 - prefer-stable - Windows | [38752468020](https://github.com/laravel/framework/actions/runs/38752468020) | **full log** | - | gh api ok |  |
| 116482125627 | 13.x | Database Driver | [38752468104](https://github.com/laravel/framework/actions/runs/38752468104) | **full log** | - | gh api ok |  |
| 116482126040 | 13.x | Sync Driver | [38752468104](https://github.com/laravel/framework/actions/runs/38752468104) | **full log** | - | gh api ok |  |
| 116483554788 | 13.x | PHP 8.4 - PHPUnit 13.0.3 - prefer-lowest | [38752880244](https://github.com/laravel/framework/actions/runs/38752880244) | **full log** | - | gh api ok |  |
| 116483555492 | 13.x | Beanstalkd Driver (pda/pheanstalk:^8) | [38752880493](https://github.com/laravel/framework/actions/runs/38752880493) | **full log** | - | gh api ok |  |
| 116483556863 | 13.x | Redis:8.0 (phpredis) Driver | [38752880390](https://github.com/laravel/framework/actions/runs/38752880390) | **full log** | - | gh api ok |  |
| 116483556912 | 13.x | Redis Cluster (predis) Driver | [38752880390](https://github.com/laravel/framework/actions/runs/38752880390) | **full log** | - | gh api ok |  |
| 116484612104 | 13.x | Sync Driver | [38753177061](https://github.com/laravel/framework/actions/runs/38753177061) | **full log** | - | gh api ok |  |
| 116484612452 | 13.x | Database Driver | [38753177061](https://github.com/laravel/framework/actions/runs/38753177061) | **full log** | - | gh api ok |  |
| 116484612762 | 13.x | Redis:8.0 unit testing | [38753177248](https://github.com/laravel/framework/actions/runs/38753177248) | **full log** | - | gh api ok |  |
| 116484613017 | 13.x | Redis:7.0 (predis) Driver | [38753177248](https://github.com/laravel/framework/actions/runs/38753177248) | **full log** | - | gh api ok |  |
| 116484613143 | 13.x | PHP 8.5 - PHPUnit 11.5.50 - prefer-stable - Windows | [38753177173](https://github.com/laravel/framework/actions/runs/38753177173) | **full log** | - | gh api ok |  |
| 116484613697 | 13.x | MySQL 8.4 | [38753177388](https://github.com/laravel/framework/actions/runs/38753177388) | **full log** | - | gh api ok |  |
| 116484614098 | 13.x | PHP 8.4 - PHPUnit 12.5.8 - prefer-lowest | [38753177173](https://github.com/laravel/framework/actions/runs/38753177173) | **full log** | - | gh api ok |  |
| 116484614168 | 13.x | PostgreSQL 18 | [38753177388](https://github.com/laravel/framework/actions/runs/38753177388) | **full log** | - | gh api ok |  |
| 127928583886 | 13.x | Facade DocBlocks | [42228665002](https://github.com/laravel/framework/actions/runs/42228665002) | **full log** | - | gh api ok |  |
| 128415329804 | 13.x | Facade DocBlocks | [42376596038](https://github.com/laravel/framework/actions/runs/42376596038) | **full log** | - | gh api ok |  |
| 128453367680 | master | PHP 8.5 - PHPUnit 11.5.50 - prefer-lowest | [42389328171](https://github.com/laravel/framework/actions/runs/42389328171) | **full log** | - | gh api ok | PHP Fatal error:  A never-returning method must not return in /home/runner/work/framework/framework/vendor/jasonmccreary/double/src/Engine/ClassGenerator.php(148) : eval()'d code on line 581 |
| 130577918171 | 13.x | Redis Cluster (phpredis) Driver | [43036881971](https://github.com/laravel/framework/actions/runs/43036881971) | **full log** | - | gh api ok |  |
| 130581065813 | 13.x | Redis Cluster (phpredis) Driver | [43037758604](https://github.com/laravel/framework/actions/runs/43037758604) | **full log** | - | gh api ok |  |
| 130582276397 | master | Redis Cluster (predis) Driver | [43038105552](https://github.com/laravel/framework/actions/runs/43038105552) | **full log** | - | gh api ok |  |
| 130582510102 | master | Redis Cluster (phpredis) Driver | [43038173854](https://github.com/laravel/framework/actions/runs/43038173854) | **full log** | - | gh api ok |  |
| 130582862847 | 13.x | Redis Cluster (predis) Driver | [43038273063](https://github.com/laravel/framework/actions/runs/43038273063) | **full log** | - | gh api ok |  |
| 130586203697 | 13.x | Redis Cluster (predis) Driver | [43039220697](https://github.com/laravel/framework/actions/runs/43039220697) | **full log** | - | gh api ok |  |
| 130586696818 | 13.x | Redis Cluster (phpredis) Driver | [43039361774](https://github.com/laravel/framework/actions/runs/43039361774) | **full log** | - | gh api ok |  |
| 130586990871 | 13.x | Redis Cluster (phpredis) Driver | [43039445846](https://github.com/laravel/framework/actions/runs/43039445846) | **full log** | - | gh api ok |  |
| 130587808227 | 13.x | Redis Cluster (predis) Driver | [43039679573](https://github.com/laravel/framework/actions/runs/43039679573) | **full log** | - | gh api ok |  |
| 130588314837 | 13.x | Redis Cluster (phpredis) Driver | [43039824203](https://github.com/laravel/framework/actions/runs/43039824203) | **full log** | - | gh api ok |  |
| 133404944764 | split-via-actions-12.x | Redis Cluster (predis) Driver | [43897507114](https://github.com/laravel/framework/actions/runs/43897507114) | **full log** | - | gh api ok |  |
| 140541621138 | 13.x | PHP 8.5 - PHPUnit 11.5.50 - prefer-stable | [46009656052](https://github.com/laravel/framework/actions/runs/46009656052) | **full log** | - | gh api ok |  |
| 143581732104 | 13.x | PHP 8.3 - PHPUnit 12.5.8 - prefer-lowest | [46915359388](https://github.com/laravel/framework/actions/runs/46915359388) | **full log** | - | gh api ok |  |
| 146749008601 | 13.x | SQL Server 2022 | [47853740747](https://github.com/laravel/framework/actions/runs/47853740747) | **full log** | - | gh api ok |  |
| 146752498440 | 13.x | Facade DocBlocks | [47854721341](https://github.com/laravel/framework/actions/runs/47854721341) | **full log** | - | gh api ok |  |
| 146752749763 | 13.x | Facade DocBlocks | [47854790468](https://github.com/laravel/framework/actions/runs/47854790468) | **full log** | - | gh api ok |  |
| 146764899613 | 13.x | Facade DocBlocks | [47858227586](https://github.com/laravel/framework/actions/runs/47858227586) | **full log** | - | gh api ok |  |
| 151776309627 | 13.x | Source Code | [49324438645](https://github.com/laravel/framework/actions/runs/49324438645) | **full log** | - | gh api ok |  |
| 151778036641 | 13.x | Source Code | [49324923425](https://github.com/laravel/framework/actions/runs/49324923425) | **full log** | - | gh api ok |  |
| 151784036464 | 13.x | Source Code | [49326599396](https://github.com/laravel/framework/actions/runs/49326599396) | **full log** | - | gh api ok |  |
| 151785831472 | 13.x | Source Code | [49327104828](https://github.com/laravel/framework/actions/runs/49327104828) | **full log** | - | gh api ok |  |
| 151786280631 | 13.x | Source Code | [49327229328](https://github.com/laravel/framework/actions/runs/49327229328) | **full log** | - | gh api ok |  |
| 151907106666 | 13.x | Source Code | [49360814406](https://github.com/laravel/framework/actions/runs/49360814406) | **full log** | - | gh api ok |  |
