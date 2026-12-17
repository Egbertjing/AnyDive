#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sdk="$ANDROID_HOME"
tools="$sdk/build-tools/${ANDROID_BUILD_TOOLS:-36.0.0}"
jar="$sdk/platforms/${ANDROID_PLATFORM:-android-37.0}/android.jar"
export PATH="$JAVA_HOME/bin:$tools:$PATH"
mkdir -p .build
out="$(mktemp -d "$PWD/.build/android.XXXXXX")"
mkdir -p "$out/classes" "$out/assets"
cp ../web/{app.js,pcm.js,style.css,index.html} "$out/assets/"
aapt2 compile --dir res -o "$out/res.zip"
aapt2 link -I "$jar" --manifest AndroidManifest.xml -A "$out/assets" -o "$out/base.apk" "$out/res.zip"
javac -encoding UTF-8 --release 8 -classpath "$jar" -d "$out/classes" MainActivity.java
jar cf "$out/classes.jar" -C "$out/classes" .
d8 --min-api 26 --lib "$jar" --output "$out" "$out/classes.jar"
(cd "$out" && zip -q base.apk classes.dex)
zipalign -f -p 4 "$out/base.apk" "$out/aligned.apk"
key=".build/local.jks"
if [[ ! -f "$key" ]]; then
    keytool -genkeypair -keystore "$key" -storepass android -keypass android \
        -alias anydive -keyalg RSA -keysize 2048 -validity 3650 -dname "CN=AnyDive Local Test"
fi
apk="$PWD/.build/AnyDive-Mobile.apk"
apksigner sign --ks "$key" --ks-pass pass:android --out "$apk" "$out/aligned.apk"
apksigner verify --verbose "$apk"
echo "$apk"
