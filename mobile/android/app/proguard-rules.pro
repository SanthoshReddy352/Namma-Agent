# kotlinx.serialization
-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.**
-keepclassmembers class kotlinx.serialization.json.** { *** Companion; }
-keepclasseswithmembers class kotlinx.serialization.json.** { kotlinx.serialization.KSerializer serializer(...); }
-keep,includedescriptorclasses class com.namma.agent.**$$serializer { *; }
-keepclassmembers class com.namma.agent.** { *** Companion; }
-keepclasseswithmembers class com.namma.agent.** { kotlinx.serialization.KSerializer serializer(...); }
# OkHttp
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
# WorkManager's database (Room) is created by reflection: keep generated databases'
# no-arg constructors, or a minified build crashes at launch (NoSuchMethodException
# WorkDatabase_Impl.<init>, found 2026-12-15 on the first R8 build since AGP 9).
-keep class * extends androidx.room.RoomDatabase { <init>(); }
