// Source-space effects, before title, spectrum and lyric composition.
// fx packs (enveloped strength, seconds * speed, direction, has region).
// One bit per effect: 0-30 in fxFlags, the rest in fxFlags2.
uniform int fxFlags, fxFlags2;
uniform vec4 fx[39], fxBox[32];
// Per region effect: size, density. Optional colours: up to three packed 0xRRGGBB, then how many.
uniform vec2 fxShape[32];
uniform vec4 fxTint[32];
uniform vec3 fxHead[2];
// Placed meteor: from.xy, to.xy | on, delay s, duration s, run s | erase x, y, radius, on.
uniform vec4 meteorPath, meteorTime, meteorErase;
uniform sampler2D people;
bool enabled(int k) { return k<31 ? (fxFlags & (1 << k)) != 0 : (fxFlags2 & (1 << (k-31))) != 0; }
const int LIGHT_DRIFT=0, BLOOM=1, BREATH_LENS=2, RAIN=3, SNOW=4,
          PETALS=5, LEAVES=6, DUST=7, METEOR=8, WATER=9, MIST=10, CLOTH=11,
          TREE=12, AURORA=13, LIGHTNING=14, STARLIGHT=15, FIREWORKS=16,
          RAINBOW=17, LANTERNS=18, FIREFLIES=19, EMBERS=20, BUBBLES=21, BOKEH=22,
          SMOKE=23, CONFETTI=24, HEARTS=25, DANDELION=26, CANDLE=27, CAUSTICS=28,
          HEAT_HAZE=29, FLARE=30, PASSING=31, NEON=32, GLASS_RAIN=33, OLD_FILM=34,
          FOREGROUND=35, TRAVEL=36, CHEST=37, HAIR=38;
const float TAU = 6.2831853;
const vec2 aspect = vec2(1.7777778, 1.);
float boxMask(int k, vec2 p) {
    if (fx[k].w < .5) return 1.;
    vec4 r = fxBox[k-3];
    vec2 d = min(p-r.xy, r.zw-p)/max(r.zw-r.xy,vec2(.0001));
    return smoothstep(0., .085, min(d.x,d.y));
}
// The director's colour number i (the last one repeats), or the built-in tint.
vec3 tone(int k, vec3 tint, int i) {
    vec4 t = fxTint[k-3];
    if (t.w < .5) return tint;
    float v = t[min(i, int(t.w)-1)];
    return vec3(floor(v/65536.), mod(floor(v/256.),256.), mod(v,256.))/255.;
}
// One of the director's colours for a particle with random number pick, 0..1.
vec3 hue(int k, vec3 tint, float pick) { return tone(k, tint, int(pick*fxTint[k-3].w)); }
float waves(vec2 p, float time, float dir) {
    vec2 q = p * vec2(89., 240.);
    return .53*sin(q.y + 1.8*sin(q.x*.14 + time) + 2.7*time)
         + .31*sin(1.75*q.y - .42*q.x*dir - 3.5*time)
         + .16*sin(.58*q.y + .23*q.x*dir + time*1.7);
}
float gust(vec2 p, float time, float dir) {
    float k = p.x*6.*dir - 1.7*time + p.y*3.;
    return dir*(.52*sin(k)+.32*sin(1.69*k+.82*time)+.16*sin(.7*k+time*3.1));
}
vec2 depthTravel(vec2 p) {
    // Sample an inverse-depth field for a lateral, slightly curved camera path.
    // Reserve overscan. Reduce displacement if the new ray crosses a depth edge.
    float s = fx[TRAVEL].x;
    float phase = smoothstep(0., 1., u);
    vec2 orbit = vec2((phase-.5)*fx[TRAVEL].z, .13*sin(phase*3.14159));
    vec2 q = mix(p,vec2(.5),s*.028);
    float z = textureLod(depthMap, q, 1.75).r;
    vec2 next = q + s*orbit*(.008 + .019*z);
    return mix(q,next,1.-smoothstep(.035,.18,abs(sampleDepth(next)-z)));
}
// #include shot_effects_more.glsl
vec2 materialPoint(vec2 p, vec3 mat, float shield) {
    vec2 offset = vec2(0.);
    if (enabled(WATER)) {
        vec4 f = fx[WATER];
        float bank = f.w > .5 ? fxBox[WATER-3].y : waterline;
        float wet = smoothstep(bank,bank+.055,p.y)*boxMask(WATER,p);
        float wave = waves(p,f.y,f.z);
        offset += vec2(.00055*f.z, .0028)*wet*wave*f.x*(1.-shield);
    }
    if (enabled(CLOTH)) {
        vec4 f = fx[CLOTH], r = fxBox[CLOTH-3];
        vec2 q = (p-r.xy)/max(r.zw-r.xy,vec2(.001));
        float swing = gust(q*vec2(.42,.65), f.y, f.z);
        // Top rail is fixed. The hem has the greatest displacement.
        offset.x += f.x*boxMask(CLOTH,p)*(1.-shield)*(.023*(r.z-r.x))*q.y*swing;
    }
    if (enabled(TREE)) {
        vec4 f = fx[TREE];
        vec3 a = textureLod(plate,p,1.).rgb;
        float green = smoothstep(.005,.075,a.g-max(a.r*.87,a.b));
        float branch = gust(p*2.1, f.y*.74, f.z);
        float leaf = gust(p*14.,f.y*1.83,f.z);
        float leafMask = mix(green,1.,f.w)*boxMask(TREE,p)*(1.-shield);
        offset += f.x*leafMask*vec2(.0024*branch+.00064*leaf, .001*leaf-.0007*branch);
    }
    if (enabled(HEAT_HAZE)) offset += heatHaze(p, shield);
    if (enabled(CHEST) || enabled(HAIR)) {
        for(int i=0;i<2;i++) {
            vec3 head = fxHead[i];
            if(head.z<=0.) continue;
            vec2 q = (p-head.xy)*aspect/head.z;
            if(enabled(CHEST)) {
                float a = fx[CHEST].y * TAU/(4.6+.43*float(i)) + float(shotId)*1.81 + float(i);
                float inhale = .83*sin(a) - .17*cos(2.*a);
                float chest = exp(-sq(q.x/.91)-sq((q.y-1.21)/.67))*smoothstep(.49,.87,q.y);
                vec2 lift = vec2(-.009*q.x,.012-.003*q.y);
                offset += fx[CHEST].x*lift*chest*inhale*smoothstep(.36,.88,mat.b)*head.z/aspect;
            }
            if(enabled(HAIR)) {
                vec4 f = fx[HAIR];
                // Even a loose segmentation edge must not move the lashes.
                float clearEyes = smoothstep(.34,.46,max(abs(q.x),abs(q.y)*2.6));
                float ends = clearEyes*smoothstep(.27,.81,length(q*vec2(1.38,1.)));
                float gate = ends*(1.-smoothstep(.83,1.63,length(q*vec2(1.2,.75))));
                float wind = gust(q*.44,f.y,f.z)+.18*gust(q*vec2(3.,.7),f.y*1.75,f.z);
                offset += f.x*vec2(.017*wind,-.004*abs(wind))*gate*smoothstep(.39,.91,mat.g)*head.z/aspect;
            }
        }
    }
    vec2 border = min(p,1.-p);
    float gate = smoothstep(0.,.02,min(border.x,border.y));
    float dz = abs(sampleDepth(p)-sampleDepth(p+offset));
    return p + offset*gate*(1.-smoothstep(.045,.16,dz));
}

vec3 highlight(vec2 p) {
    // Use the real light distribution of the photographic plate.
    vec3 halo = vec3(0.);
    for(int i=0;i<8;i++) {
        float a = (float(i)+.125)*TAU/8.;
        vec2 r = vec2(cos(a),sin(a))/aspect;
        vec3 inner = textureLod(plate,p+r*.005,2.4).rgb;
        vec3 outer = textureLod(plate,p+r*.018,4.1).rgb;
        halo += .085*inner*smoothstep(.68,1.,max(inner.r,max(inner.g,inner.b)));
        halo += .04*outer*smoothstep(.62,.94,max(outer.r,max(outer.g,outer.b)));
    }
    return halo;
}
vec3 cloudLight(vec3 c, vec2 p, float z, float protect) {
    if(enabled(LIGHT_DRIFT)) {
        vec4 f = fx[LIGHT_DRIFT];
        vec2 wind = vec2(f.z,-.35)*f.y;
        vec2 q = (p-lightPt)*aspect;
        float patches = .62*sampleNoise(q*5.-wind*.42)+.38*sampleNoise(q*16.-wind*1.21);
        float shade = smoothstep(.27,.74,patches)-.45;
        vec3 tint = mix(vec3(.78,.91,1.),vec3(1.,.88,.6),warm);
        c += f.x*(1.-.87*protect)*shade*.52*tint*c*(1.28-c);
    }
    if(enabled(BLOOM)) c += fx[BLOOM].x*.62*highlight(p)*(1.-c)*(1.-.78*protect);
    if(enabled(WATER)) {
        vec4 f = fx[WATER];
        float bank = f.w>.5 ? fxBox[WATER-3].y : waterline;
        float wet = smoothstep(bank,bank+.06,p.y)*boxMask(WATER,p)*(1.-protect);
        float glint = smoothstep(.51,.92,waves(p,f.y,f.z));
        c += wet*f.x*glint*(1.-c)*(.075+.28*c);
    }
    if(enabled(MIST)) {
        vec4 f = fx[MIST];
        vec2 q = p*vec2(5.,10.)-vec2(f.z*.29,-.051)*f.y;
        float mist = .55*sampleNoise(q)+.31*sampleNoise(q*1.83)+.14*sampleNoise(q*4.);
        float trans = exp(-.80*f.x*boxMask(MIST,p)*mist*sq(1.-.9*z)*(1.-.73*protect));
        c = mix(mix(vec3(.70,.79,.88),vec3(.93,.87,.76),warm),c,trans);
    }
    return c;
}

// Three depth planes in source space. Continuous cell coordinates advect the
// particles through the frame. Each particle keeps its ID while it travels.
vec3 scatter(vec3 c, int k, vec2 p, float depth, float shield) {
    vec4 f=fx[k];
    float alpha = f.x * boxMask(k,p) * (1.-.93*shield);
    if(alpha<.001) return c;
    for(int j=0;j<3;j++) {
        float layer = .24+.33*float(j);
        float vis = 1.-smoothstep(layer-.02,layer+.10,depth);
        if(vis<.001) continue;
        vec2 v = mix(p, uv, layer*.28)*aspect;
        float a = f.y * (.55+layer);
        float drift = (k==RAIN?.108:k==SNOW?.029:k==DUST?.015:.048) * f.z;
        float fall = (k==RAIN?.81:k==SNOW?.087:k==DUST?-.012:k==LEAVES?.155:.116);
        float density = (k==RAIN?17.:k==SNOW?12.:k==DUST?9.:5.5)/(layer+.55)/fxShape[k-3].x;
        vec2 grid = (v-vec2(drift,fall)*a)*density;
        grid += float(j*119+k*11+shotId*13);
        vec2 cell = floor(grid);
        vec3 rnd;
        rnd.x = sampleNoise(cell+.5);
        rnd.y = sampleNoise(cell+vec2(93.5,.5));
        rnd.z = sampleNoise(cell+vec2(.5,121.5));
        if(rnd.z > (k==RAIN?.7:.50)*fxShape[k-3].x*fxShape[k-3].y) continue;
        float phase = rnd.y*TAU+a*(1.4+1.8*rnd.x);
        vec2 d = fract(grid)-.5 - (rnd.xy-.5)*.39;
        if(k!=RAIN) d-=vec2(.145*sin(phase), .066*cos(.75*phase));
        float size = (.54+.88*rnd.x)*(.58+.58*layer);
        float blur = j==2?1.8:1.;
        float hit;
        vec3 tint=vec3(.95,.96,1.);
        if (k==RAIN) {
            d.x -= d.y*drift/fall;
            float line = size*.186;
            hit = (1.-smoothstep(.001,.016*blur,abs(d.x)))*(1.-smoothstep(.0,line,abs(d.y)))*.54;
            tint=vec3(.73,.85,.99);
        } else if(k==SNOW || k==DUST) {
            float radius = (k==DUST?.014:.027)*size*blur;
            hit = exp(-sq(length(d)/radius))*(k==DUST?.84:1.);
            if(k==DUST) {
                tint=vec3(1.,.89,.65);
                hit*= (.35+.65*spot(p,lightPt,.39))*(.73+.27*sin(phase));
            }
        } else {
            float b = phase*.66 + rnd.x*TAU;
            vec2 r = mat2(cos(b),-sin(b),sin(b),cos(b))*d/(.065*size);
            r.y /= .35+.65*abs(cos(phase));
            r.y += .18*sq(r.x);
            float edge = length(r*vec2(1., k==PETALS?1.44:1.91));
            if(k==LEAVES) edge+=.22*abs(r.x*r.y);
            hit=1.-smoothstep(.7-.23*blur,1.+.2*blur,edge);
            tint = k==PETALS ? mix(vec3(.94,.37,.52),vec3(1.,.91,.85),rnd.x)
                             : mix(vec3(.46,.21,.073),vec3(.91,.68,.22),rnd.y);
            tint = hue(k,tint,k==PETALS?rnd.x:rnd.y);
            tint *= .82+.18*cos(phase);
        }
        c=mix(c,tint,clamp(hit*alpha*vis*(j==2?.56:.86),0.,1.));
    }
    return c;
}

// Shooting stars across distant sky. Each of five lanes fires on its own
// clock: a bright head with a thin tapering tail, then a pause. The start
// point, angle and length are fixed per flight, so frames stay deterministic.
// A meteor painted into the picture: fill a soft disc from the ring around it.
vec3 eraseMeteor(vec3 c, vec2 p) {
    vec2 e = (p-meteorErase.xy)*aspect;
    float r = meteorErase.z;
    float w = 1.-smoothstep(.55*r, r, length(e));
    if(w<.001) return c;
    vec3 ring = vec3(0.);
    for(int i=0;i<8;i++) {
        float a = (float(i)+.5)*TAU/8.;
        ring += textureLod(plate, meteorErase.xy + 1.45*r*vec2(cos(a),sin(a))/aspect, 1.5).rgb;
    }
    return mix(c, ring/8., w);
}
// One streak from from_xy to to_xy, starting delay_s into the photo run.
float meteorStreak(vec2 q, vec2 a, vec2 b, float s, float tailLen, float width) {
    vec2 dir = normalize(b-a);
    vec2 d = q - mix(a,b,clamp(s,0.,1.));
    float along = dot(d,-dir);
    float across = dot(d,vec2(-dir.y,dir.x));
    float tail = min(tailLen, length(b-a)*clamp(s,0.,1.)+.004);
    float trail = step(0.,along) * (1.-smoothstep(0.,tail,along));
    float streak = exp(-sq(across/(width+.0016*trail))) * trail*trail;
    return .95*streak + 1.3*exp(-dot(d,d)/sq(.0055));
}
vec3 meteors(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[METEOR];
    if(meteorErase.w>.5) c = eraseMeteor(c,p);
    float alpha = f.x * boxMask(METEOR,p) * (1.-shield) * (1.-smoothstep(.5,.78,depth));
    if(alpha<.001) return c;
    vec2 q = p*aspect;
    if(meteorTime.x>.5) {
        float s = (meteorTime.w-meteorTime.y)/meteorTime.z;
        if(s<0. || s>1.) return c;
        vec2 a = meteorPath.xy*aspect, b = meteorPath.zw*aspect;
        float life = smoothstep(0.,.08,s) * (1.-smoothstep(.8,1.,s));
        float hit = meteorStreak(q, a, b, s, clamp(.35*length(b-a),.08,.32), .0014);
        return c + vec3(.86,.92,1.) * hit * life * alpha * (1.-.55*c);
    }
    for(int i=0;i<5;i++) {
        float fi = float(i);
        float period = 1.9 + .47*fi;
        float clock = f.y/period + fi*.61 + float(shotId)*.37;
        float flight = floor(clock);
        float s = fract(clock)/.42;              // flying for 42% of each cycle
        if(s>1.) continue;
        vec2 seed = vec2(flight*7.31 + fi*37.7, fi*19.3 + float(shotId)*5.1);
        float r1 = sampleNoise(seed+.5);
        float r2 = sampleNoise(seed+vec2(93.5,.5));
        float r3 = sampleNoise(seed+vec2(.5,121.5));
        vec2 dir = normalize(vec2(f.z*(.8+.5*r2), .32+.38*r1));
        float len = .45 + .35*r3;
        vec2 head = vec2(mix(.06,1.72,r1), mix(.02,.42,r2)) - dir*len*.5 + dir*len*s;
        vec2 d = q - head;
        float along = dot(d,-dir);
        float across = dot(d,vec2(-dir.y,dir.x));
        float tail = (.15 + .10*r2) * smoothstep(0.,.35,s);
        float trail = step(0.,along) * (1.-smoothstep(0.,tail,along));
        float streak = exp(-sq(across/(.0012+.0016*trail+.0008*r3))) * trail*trail;
        float glow = exp(-dot(d,d)/sq(.0055));
        float life = smoothstep(0.,.1,s) * (1.-smoothstep(.72,1.,s));
        vec3 tint = mix(vec3(.80,.89,1.), vec3(1.,.94,.82), r3);
        c += tint * (.95*streak + 1.3*glow) * life * alpha * (1.-.55*c);
    }
    return c;
}

vec3 foregroundEdge(vec3 c,vec2 p,float shield) {
    vec4 f = fx[FOREGROUND];
    float x = f.z<0.?uv.x:1.-uv.x;
    if(x>.38) return c;
    // Soft near silhouettes take their tint and drift from the occupied edge.
    float d = .057*sin(f.y*.67 + float(shotId)) + .13*(u-.5);
    float mass=0.;
    for(int i=0;i<6;i++) {
        float fi=float(i);
        vec2 q=vec2(x-d-.077*sin(11.*fi),uv.y-.22*fi+.06*sin(f.y*.56+fi));
        q.y+=q.x*.7*cos(fi*5.);
        mass+=exp(-sq(q.x/.116)-sq(q.y/.072));
    }
    vec3 shade = textureLod(plate,vec2(f.z<0.?.028:.972,p.y),5.).rgb;
    return mix(c,shade*.44,f.x*min(.86,mass)*smoothstep(.0,.26,.38-x)*(1.-shield));
}
vec3 finishEffects(vec3 c,vec2 p,float z,float shield) {
    // Sky lights sit behind the mist, air and foreground.
    if(enabled(RAINBOW)) c=rainbow(c,p,z,shield);
    if(enabled(STARLIGHT)) c=starlight(c,p,z,shield);
    if(enabled(AURORA)) c=aurora(c,p,z,shield);
    if(enabled(LIGHTNING)) c=lightning(c,p,z,shield);
    if(enabled(FIREWORKS)) c=fireworks(c,p,z,shield);
    if(enabled(LANTERNS)) c=skyLanterns(c,p,z,shield);
    c = cloudLight(c,p,z,shield);
    if(enabled(CAUSTICS)) c=caustics(c,p,shield);
    if(enabled(NEON)) c=neonGlow(c,p,z,shield);
    if(enabled(PASSING)) c=passingLight(c,p,z,shield);
    for(int k=RAIN;k<=DUST;k++) if(enabled(k)) c=scatter(c,k,p,z,shield);
    if(enabled(METEOR)) c=meteors(c,p,z,shield);
    if(enabled(CANDLE)) c=candlelight(c,p,z,shield);
    if(enabled(SMOKE)) c=smoke(c,p,z,shield);
    if(enabled(EMBERS)) c=embers(c,p,z,shield);
    if(enabled(FIREFLIES)) c=fireflies(c,p,z,shield);
    if(enabled(DANDELION)) c=dandelion(c,p,z,shield);
    if(enabled(CONFETTI)) c=confetti(c,p,z,shield);
    if(enabled(HEARTS)) c=hearts(c,p,z,shield);
    if(enabled(BUBBLES)) c=bubbles(c,p,z,shield);
    if(enabled(BOKEH)) c=bokehLights(c,p,shield);
    if(enabled(FOREGROUND)) c=foregroundEdge(c,p,shield);
    if(enabled(FLARE)) c=lensFlare(c,p,shield);
    if(enabled(GLASS_RAIN)) c=glassRain(c,p,shield);
    if(enabled(OLD_FILM)) c=oldFilm(c,p,shield);
    return c;
}
