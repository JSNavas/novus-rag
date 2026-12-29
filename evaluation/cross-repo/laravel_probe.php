<?php // Migrates in memory and calls every route of the real API. Prints JSON.
chdir($argv[1]);
foreach(['APP_ENV'=>'testing','APP_KEY'=>'base64:'.base64_encode(str_repeat('k',32)),'JWT_SECRET'=>str_repeat('s',40),'DB_CONNECTION'=>'sqlite','DB_DATABASE'=>':memory:','CACHE_DRIVER'=>'array','SESSION_DRIVER'=>'array','QUEUE_DRIVER'=>'sync','APP_DEBUG'=>'true','APP_LOG'=>'errorlog'] as $k=>$v){putenv("$k=$v");$_ENV[$k]=$v;$_SERVER[$k]=$v;}
$out=['calls'=>[]];
try{
 require 'vendor/autoload.php'; $app=require 'bootstrap/app.php';
 $app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();
 error_reporting(E_ALL & ~E_DEPRECATED & ~E_NOTICE);
 Illuminate\Support\Facades\Artisan::call('migrate',['--force'=>true]);
 foreach(['users','articles'] as $t) $out[$t]=Illuminate\Support\Facades\Schema::getColumnListing($t);
 $k=$app->make(Illuminate\Contracts\Http\Kernel::class);
 $call=function($name,$m,$u,$b=[],$tok=null) use($k,$app,&$out){
  $s=['HTTP_ACCEPT'=>'application/json','CONTENT_TYPE'=>'application/json']; if($tok)$s['HTTP_AUTHORIZATION']="Bearer $tok";
  $r=$k->handle(Illuminate\Http\Request::createFromBase(Symfony\Component\HttpFoundation\Request::create("/api$u",$m,[],[],[],$s,json_encode($b))));
  $j=json_decode($r->getContent(),true); $out['calls'][$name]=[$r->getStatusCode(),isset($j['errors']['trace'])?['message'=>$j['errors']['message']]:$j]; return $j; };
 $u=['username'=>'ana','email'=>'ana@example.com','password'=>'password123'];
 $t=$call('register','POST','/users',['user'=>$u])['user']['token']??null;
 $call('register2','POST','/users',['user'=>['username'=>'bob','email'=>'bob@example.com','password'=>'password123']]);
 foreach(['/users/login','/users/session'] as $p) $call("login $p",'POST',$p,['user'=>$u]);
 foreach(['bio','about'] as $f) $call("user $f",'PUT','/user',['user'=>[$f=>"value $f"]],$t);
 $call('profile','GET','/profiles/ana',[],$t);
 foreach(['follow','followers'] as $p){$call("POST $p",'POST',"/profiles/bob/$p",[],$t);$call("DELETE $p",'DELETE',"/profiles/bob/$p",[],$t);}
 $a=null; foreach(['description','summary'] as $f){$j=$call("article $f",'POST','/articles',['article'=>['title'=>"T $f",'body'=>'b',$f=>'a summary']],$t);
  if(isset($j['article']['slug'])){$a=$j['article']['slug'];$call("update $f",'PUT',"/articles/$a",['article'=>[$f=>'another summary']],$t);}}
 $a=$a??'x'; $call('list','GET','/articles',[],$t); $call('fav','POST',"/articles/$a/favorite",[],$t);
 foreach(['comments','notes'] as $p){$j=$call("POST $p",'POST',"/articles/$a/$p",['comment'=>['body'=>'hello']],$t);$call("GET $p",'GET',"/articles/$a/$p",[],$t);if(isset($j['comment']['id']))$call("DELETE $p",'DELETE',"/articles/$a/$p/".$j['comment']['id'],[],$t);}
}catch(Throwable $e){$out['error']=get_class($e).': '.substr($e->getMessage(),0,300);}
echo "\n@@",json_encode($out);
