// The scenic effects (sky, floating accents, atmosphere), included by shot_effects.glsl.
// Every value is a function of the photo clock, so any frame renders the same alone.
// heat_haze bends the picture itself, so materialPoint() applies it.
vec3 hash3(vec2 p) {
    vec3 q = fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));
    q += dot(q, q.yxz+33.33);
    return fract((q.xxy+q.yzz)*q.zyx);
}
// Smooth or jagged one-dimensional noise, 0..1.
float ramp(float x, float seed) {
    float i = floor(x), f = fract(x);
    return mix(hash3(vec2(i,seed)).x, hash3(vec2(i+1.,seed)).x, f*f*(3.-2.*f));
}
float jag(float x, float seed) {
    float i = floor(x);
    return mix(hash3(vec2(i,seed)).x, hash3(vec2(i+1.,seed)).x, fract(x)) - .5;
}
// Smooth two-dimensional noise, 0..1, free of the texture's bilinear creases.
float mist2(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f*f*f*(f*(f*6.-15.)+10.);
    return mix(mix(hash3(i).x,hash3(i+vec2(1.,0.)).x,f.x),
               mix(hash3(i+vec2(0.,1.)).x,hash3(i+vec2(1.,1.)).x,f.x),f.y);
}
// Position inside the marked region, 0..1.
vec2 inBox(int k, vec2 p) {
    vec4 r = fxBox[k-3];
    return (p-r.xy)/max(r.zw-r.xy, vec2(.001));
}
float farSky(int k, vec2 p, float depth, float shield) {
    return fx[k].x * boxMask(k,p) * (1.-shield) * (1.-smoothstep(.15,.36,depth));
}
vec3 addLight(vec3 c, vec3 light) { return c + light*(1.-.6*min(c,vec3(1.))); }

vec3 starlight(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[STARLIGHT];
    float alpha = farSky(STARLIGHT,p,depth,shield);
    if(alpha<.001) return c;
    // Stars belong to dark sky, never to a bright cloud, moon or window.
    alpha *= 1.-smoothstep(.24,.52,dot(textureLod(plate,p,3.).rgb,vec3(.23,.68,.09)));
    vec2 shape = fxShape[STARLIGHT-3];
    vec3 sum = vec3(0.);
    for(int j=0;j<2;j++) {
        float density = (j==0 ? 30. : 11.)/shape.x;
        vec2 grid = p*aspect*density + float(j*41+shotId*7);
        vec2 cell = floor(grid);
        vec3 a = hash3(cell), b = hash3(cell+57.3);
        if(a.z > (j==0?.42:.36)*shape.x*shape.y) continue;
        vec2 d = (fract(grid)-.5-(a.xy-.5)*.55)/density;
        float beat = .5+.5*sin(f.y*(1.1+2.3*b.x)+b.y*TAU);
        float shine = mix(.22,1.,beat*beat);
        float r = (j==0 ? .0010+.0008*b.z : .0017+.0009*b.z)*shape.x;
        float hit = exp(-dot(d,d)/sq(r));
        if(j==1) {
            // The few bright ones grow a fine four-point glint as they peak.
            float arm = (.006+.017*beat*b.z)*shape.x, thin = .0009*shape.x;
            vec2 e = abs(d);
            hit += .75*beat*(exp(-sq(e.y/thin))*max(0.,1.-e.x/arm)+exp(-sq(e.x/thin))*max(0.,1.-e.y/arm));
            hit += .20*exp(-dot(d,d)/sq(.0075*shape.x));
        }
        sum += hue(STARLIGHT,mix(vec3(.72,.84,1.),vec3(1.,.90,.74),b.y),b.y)*hit*shine;
    }
    return addLight(c, 1.25*alpha*sum);
}

vec3 aurora(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[AURORA];
    float alpha = farSky(AURORA,p,depth,shield);
    if(alpha<.001) return c;
    vec2 q = inBox(AURORA,p);
    float x = q.x*2.4 - f.z*f.y*.035;
    // Colours run from the hem upward.
    vec3 hem = tone(AURORA,vec3(.16,1.,.52),0), middle = tone(AURORA,vec3(.18,.62,.95),1);
    vec3 crown = tone(AURORA,vec3(.66,.26,.92),2), sum = vec3(0.);
    for(int i=0;i<3;i++) {
        float fi = float(i), seed = fi*17.+float(shotId);
        // Each curtain hangs from a slowly folding lower hem.
        float fold = .10*sin(x*1.9+f.y*.23+fi*2.1) + .055*sin(x*4.7-f.y*.31+fi*4.) + .07*(ramp(x*2.6+f.y*.11,seed)-.5);
        float up = .42+.17*fi+fold-q.y;
        float height = .20+.16*ramp(x*1.7-f.y*.07,seed+5.);
        float body = smoothstep(-.035,.03,up)*exp(-max(up,0.)/height);
        float rays = .45+.55*ramp(x*15.+fold*30.+f.y*.45,seed+9.);
        rays *= .62+.38*ramp(x*41.-f.y*.6,seed+13.);
        float glow = .35+.65*ramp(x*1.2+f.y*.16,seed+21.);
        vec3 tint = mix(hem,middle,smoothstep(.05,.30,up));
        tint = mix(tint,crown,smoothstep(.20,.52,up));
        sum += tint*body*rays*glow*(1.-.22*fi);
    }
    sum *= smoothstep(0.,.16,q.y);
    return addLight(c, .92*alpha*sum);
}

float boltX(float y, float seed) {
    return .19*jag(y*4.,seed)+.085*jag(y*11.,seed+3.)+.032*jag(y*29.,seed+7.);
}
vec3 lightning(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[LIGHTNING];
    float alpha = f.x*boxMask(LIGHTNING,p)*(1.-.9*shield);
    if(alpha<.001) return c;
    // One strike in 4.4 s at normal speed: a flash, one weaker echo, a slow fade.
    // Even at double speed this stays far below three flashes a second.
    float clock = f.y/4.4;
    float strike = floor(clock);
    float seed = strike*13.7+float(shotId)*5.3+1.;
    vec3 a = hash3(vec2(seed,3.));
    float s = fract(clock)*4.4-(.35+1.1*a.x);
    if(s<0. || s>1.5) return c;
    float flash = smoothstep(0.,.05,s)*exp(-s*5.)+.42*smoothstep(.24,.31,s)*exp(-max(0.,s-.3)*4.2);
    flash *= 1.-smoothstep(1.1,1.5,s);
    vec2 q = inBox(LIGHTNING,p);
    vec4 r = fxBox[LIGHTNING-3];
    float tall = r.w-r.y;                       // region height in picture units
    float wide = (r.z-r.x)*aspect.x;
    float x0 = mix(.2,.8,a.y)*wide, reach = .62+.28*a.z;
    vec2 v = vec2(q.x*wide,q.y);
    float trunk = x0+tall*(boltX(q.y,seed)+(a.x-.5)*.5*q.y);
    float d = abs(v.x-trunk);
    float on = 1.-smoothstep(reach-.06,reach,q.y);
    float core = exp(-sq(d/.0019))*on, halo = exp(-d/.018)*on;
    for(int i=0;i<3;i++) {
        vec3 b = hash3(vec2(seed+float(i)*9.1,11.));
        float y0 = reach*(.18+.24*float(i)+.12*b.x), len = .16+.16*b.y;
        float e = q.y-y0;
        if(e<0. || e>len) continue;
        float side = b.z<.5?-1.:1.;
        float bx = x0+tall*(boltX(y0,seed)+(a.x-.5)*.5*y0+side*e*(.55+.5*b.x)+boltX(q.y,seed+31.+float(i))-boltX(y0,seed+31.+float(i)));
        float thin = 1.-e/len;
        core += .62*thin*exp(-sq((v.x-bx)/.0014));
        halo += .35*thin*exp(-abs(v.x-bx)/.012);
    }
    float sky = 1.-smoothstep(.24,.48,depth);
    float stroke = exp(-s*3.4)*smoothstep(0.,.03,s);
    float near = exp(-length(vec2(v.x-x0,(q.y-.25)*tall))/.42);
    // Clouds brighten by their own shape. The near scene receives a faint cold wash.
    vec3 light = tone(LIGHTNING,vec3(.70,.80,1.),0)*flash*((.05+.95*c)*(.22+.85*near)*sky+.16*c*(1.-sky));
    light += sky*stroke*(vec3(1.05,1.08,1.18)*core*1.5+tone(LIGHTNING,vec3(.50,.60,1.),0)*halo*.34);
    return addLight(c, alpha*light);
}

vec3 fireworks(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[FIREWORKS];
    float alpha = farSky(FIREWORKS,p,depth,shield);
    if(alpha<.001) return c;
    vec4 r = fxBox[FIREWORKS-3];
    vec2 q = (p-r.xy)*aspect, size = (r.zw-r.xy)*aspect;
    float scale = min(size.y,size.x*.75)*fxShape[FIREWORKS-3].x;
    int launchers = int(max(1.,4.*fxShape[FIREWORKS-3].y+.5));
    vec3 sum = vec3(0.);
    for(int i=0;i<launchers;i++) {
        float fi = float(i);
        float period = 3.3+.45*fi;
        float clock = f.y/period+fi*.27+.12;
        float shell = floor(clock);
        vec3 a = hash3(vec2(shell*3.7+fi*19.+float(shotId),7.)), b = hash3(vec2(shell+fi*23.,29.));
        float s = fract(clock)*period;
        vec2 at = vec2(mix(.14,.86,fract(a.x+fi*.29)),mix(.18,.46,a.y))*size;
        vec3 tint = b.x<.25?vec3(1.,.74,.32):b.x<.5?vec3(1.,.36,.46):b.x<.75?vec3(.38,.76,1.):vec3(.76,.50,1.);
        tint = hue(FIREWORKS,tint,b.x);
        if(s<.7) {
            // The climbing shell.
            float rise = 1.-sq(1.-s/.7);
            vec2 d = q-vec2(at.x+.012*sin(s*19.)*(1.-rise),mix(size.y*.95,at.y,rise));
            float tail = .075*scale*(1.-.7*rise);
            sum += vec3(1.,.80,.48)*.65*exp(-sq(d.x/.0014))*step(0.,d.y)*max(0.,1.-d.y/tail)*(1.-.5*rise);
            continue;
        }
        s = (s-.7)/2.1;
        if(s>1.) continue;
        vec2 d = q-at-vec2(0.,.15*scale*s*s);
        float dist = length(d), angle = atan(d.y,d.x)/TAU+.5;
        float fade = 1.-smoothstep(.42,1.,s);
        for(int j=0;j<2;j++) {
            float n = j==0?58.:37.;
            float slot = floor(angle*n);
            vec3 h = hash3(vec2(slot+float(j)*71.,shell*1.7+fi*5.+13.));
            float off = (angle*n-slot-.5-(h.x-.5)*.6)/n*TAU*dist;
            float radius = scale*(.21+.09*a.z)*(j==0?.66+.40*h.y:.26+.38*h.y);
            float head = radius*(1.-exp(-4.2*s));
            float tail = max(.006,head*(.78-.50*s)*(.6+.6*h.z));
            float back = head-dist;
            float line = exp(-sq(off/(.0015+.0007*h.z)))*step(0.,back)*max(0.,1.-back/tail);
            float glint = exp(-(sq(back)+sq(off))/sq(.0032));
            // Sparks crackle as they burn out.
            float burn = mix(1.,step(.35,fract(h.z*7.+f.y*(5.+3.*h.x))),.75*smoothstep(.45,.85,s));
            vec3 spark = j==0?tint:mix(tint,vec3(1.,.93,.78),.75);
            sum += (spark*line*.95+mix(spark,vec3(1.),.6)*glint*1.35)*burn*fade;
        }
        sum += tint*.20*exp(-dist/(.17*scale))*exp(-s*3.);
        sum += vec3(1.,.95,.84)*1.2*exp(-sq(dist/(.034*scale)))*exp(-s*16.);
    }
    return addLight(c, 1.15*alpha*sum);
}

// Shared drifting lattice for the airborne effects. Returns the offset from one
// particle in picture heights, or a far point when this cell holds none.
vec2 drifter(int k, int j, vec2 p, vec2 velocity, float density, float keep, float wander, out vec3 a, out vec3 b) {
    float layer = .25+.33*float(j);
    vec2 v = mix(p,uv,layer*.28)*aspect;
    vec2 grid = (v-velocity*fx[k].y*(.6+layer))*density+float(j*67+k*13+shotId*17);
    vec2 cell = floor(grid);
    a = hash3(cell); b = hash3(cell+91.7);
    if(a.z>keep*fxShape[k-3].x*fxShape[k-3].y) return vec2(9.);
    vec2 path = vec2(sin(fx[k].y*(.5+.7*b.x)+b.y*TAU),cos(fx[k].y*(.4+.6*b.z)+b.x*TAU));
    return (fract(grid)-.5-(a.xy-.5)*.34-path*wander)/density;
}
// Bigger particles need a wider lattice, so the size option scales the cells.
float lattice(int k, float density) { return density/fxShape[k-3].x; }
float layerGate(int j, float depth) {
    float layer = .25+.33*float(j);
    return 1.-smoothstep(layer-.02,layer+.10,depth);
}

vec3 fireflies(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[FIREFLIES];
    float alpha = f.x*boxMask(FIREFLIES,p)*(1.-.93*shield);
    if(alpha<.001) return c;
    vec3 sum = vec3(0.), a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(FIREFLIES,8.4-1.9*float(j));
        vec2 d = drifter(FIREFLIES,j,p,vec2(.012*f.z,-.006),density,.46,.17,a,b);
        // Each insect glows and rests on its own clock.
        float beat = sin(f.y*(1.0+.9*b.z)+b.x*TAU);
        float lit = smoothstep(-.25,.75,beat);
        float r = (.0021+.0009*float(j))*fxShape[FIREFLIES-3].x;
        float e = dot(d,d);
        float edge = 1.-smoothstep(.15,.24,length(d)*density);
        vec3 tint = hue(FIREFLIES,mix(vec3(.66,1.,.24),vec3(1.,.86,.30),b.y),b.y);
        sum += layerGate(j,depth)*lit*edge*(vec3(1.,1.,.72)*exp(-e/sq(r))*1.3
             + tint*(.55*exp(-e/sq(r*3.1))+.20*exp(-e/sq(r*7.5))));
    }
    return addLight(c, alpha*sum);
}

vec3 embers(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[EMBERS];
    float alpha = f.x*boxMask(EMBERS,p)*(1.-.93*shield);
    if(alpha<.001) return c;
    float up = 1.-inBox(EMBERS,p).y;            // 0 at the fire, 1 where they die out
    vec3 sum = vec3(0.), a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(EMBERS,13.-3.*float(j));
        vec2 wind = vec2(.050*f.z,-.150);
        vec2 d = drifter(EMBERS,j,p,wind,density,mix(.62,.20,up),.13,a,b);
        float edge = 1.-smoothstep(.2,.3,length(d)*density);
        vec2 dir = normalize(wind+vec2(.05*sin(f.y*1.3+b.y*TAU),0.));
        float along = dot(d,dir), across = dot(d,vec2(-dir.y,dir.x));
        float r = (.0019+.0017*b.x)*(1.+.35*float(j))*fxShape[EMBERS-3].x;
        float e = sq(across/r)+sq(along/(r*(1.6+2.6*b.y)));
        float heat = clamp(1.05-.75*up+.4*(b.z-.5),0.,1.);
        float flick = .55+.45*sin(f.y*(5.+6.*b.x)+b.z*TAU);
        vec3 tint = hue(EMBERS,mix(vec3(1.,.24,.05),vec3(1.,.68,.24),heat),b.z);
        sum += layerGate(j,depth)*edge*flick*(1.-.55*up)*(mix(tint,vec3(1.,.9,.6),.5*heat)*exp(-e)*2.1
             + tint*.46*exp(-dot(d,d)/sq(r*4.6)));
    }
    return addLight(c, alpha*sum);
}

vec3 bokehLights(vec3 c, vec2 p, float shield) {
    vec4 f = fx[BOKEH];
    float alpha = f.x*boxMask(BOKEH,p)*(1.-.93*shield);
    if(alpha<.001) return c;
    vec3 sum = vec3(0.), a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(BOKEH,5.4-1.2*float(j));
        vec2 d = drifter(BOKEH,j,p,vec2(.011*f.z,-.005),density,.44,.06,a,b);
        float r = (.15+.14*b.x)/density;
        float x = length(d)/r;
        float disc = (1.-smoothstep(.86,1.04,x))*(.50+.32*x*x+.30*exp(-sq((x-.9)/.075)));
        float beat = .55+.45*sin(f.y*(.45+.5*b.z)+b.y*TAU);
        vec3 tint = b.y<.5?vec3(1.,.70,.36):b.y<.72?vec3(1.,.44,.52):b.y<.88?vec3(.42,.74,1.):vec3(1.,.93,.80);
        sum += hue(BOKEH,tint*tint,b.z)*disc*beat*(.62+.12*float(j));
    }
    return c+alpha*sum*(1.-min(c,vec3(1.)));
}

vec3 bubbles(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[BUBBLES];
    float alpha = f.x*boxMask(BUBBLES,p)*(1.-.95*shield);
    if(alpha<.001) return c;
    vec3 a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(BUBBLES,6.6-1.6*float(j));
        vec2 d = drifter(BUBBLES,j,p,vec2(.018*f.z,-.062),density,.42,.09,a,b);
        float r = (.07+.13*b.x)/density;
        vec2 n = d/r;
        n *= 1.+.035*vec2(sin(f.y*2.3+b.y*TAU),-sin(f.y*2.3+b.y*TAU));
        float x = length(n);
        if(x>1.12) continue;
        float inside = 1.-smoothstep(.96,1.06,x);
        float rim = inside*smoothstep(.55,1.,x);
        // Thin-film colours slide around the rim.
        vec3 film = .55+.45*cos(TAU*(vec3(0.,.33,.67)+.55*x+.16*n.y+.10*sin(atan(n.y,n.x)*2.+f.y*.6)+b.z));
        vec3 light = film*(.10*inside+.62*rim*rim);
        light += vec3(1.)*.95*exp(-dot(n-vec2(-.42,-.46),n-vec2(-.42,-.46))/.018);
        light += vec3(1.)*.30*exp(-dot(n-vec2(.46,.50),n-vec2(.46,.50))/.035);
        c = c+layerGate(j,depth)*alpha*inside*light*(1.-.75*min(c,vec3(1.)));
    }
    return c;
}

// A drop on glass shows the scene behind it upside down, darker above, bright below.
vec3 glassDrop(vec3 c, vec2 at, vec2 n, float cover) {
    vec3 behind = textureLod(plate,clamp(at-n*vec2(.045,.08),vec2(.001),vec2(.999)),1.6).rgb;
    vec3 drop = behind*(1.02+.30*n.y)+.05;
    drop *= 1.-.42*smoothstep(.62,1.,length(n));
    drop += .75*exp(-dot(n-vec2(-.34,-.40),n-vec2(-.34,-.40))/.045);
    return mix(c,drop,cover);
}
vec3 glassRain(vec3 c, vec2 p, float shield) {
    vec4 f = fx[GLASS_RAIN];
    float alpha = min(1.,1.25*f.x)*boxMask(GLASS_RAIN,p)*(1.-.93*shield);
    if(alpha<.001) return c;
    // A marked window carries its own drops. Without a region the glass is the lens.
    vec2 q = (f.w>.5?p:uv)*aspect;
    // Resting beads form, sit and dry.
    vec2 shape = fxShape[GLASS_RAIN-3];
    vec2 grid = q*17./shape.x+float(shotId)*11.;
    vec2 cell = floor(grid);
    vec3 a = hash3(cell);
    float life = fract(f.y*(.07+.06*a.x)+a.y);
    float r = (.08+.25*a.z*a.z)*smoothstep(0.,.08,life)*(1.-smoothstep(.72,1.,life));
    vec2 n = (fract(grid)-.5-(a.yx-.5)*.44)/max(r,.001);
    if(hash3(cell+33.1).x<(.42+.45*f.x)*shape.y) c = glassDrop(c,p,n,alpha*(1.-smoothstep(.84,1.,length(n))));
    for(int j=0;j<2;j++) {
        // Heavier drops run down in stops and starts, leaving a broken trail.
        float lanes = (j==0?7.:11.)/shape.x;
        float lean = .07*f.z;
        float x = (q.x+lean*(1.-q.y))*lanes+float(j)*.37;
        float lane = floor(x);
        vec3 b = hash3(vec2(lane,float(j)*37.+float(shotId)*3.));
        float clock = f.y*(.11+.10*b.x)+b.y;
        vec3 h = hash3(vec2(lane+floor(clock)*17.,float(j)*53.+5.));
        if(h.z>(.42+.4*f.x)*shape.y) continue;
        float s = fract(clock);
        float head = 1.35*(s-.046*sin(s*TAU*3.))-.12;
        float cx = (fract(x)-.5-(h.x-.5)*.44)/lanes-.004*sin(q.y*31.+h.y*TAU);
        float size = (j==0?.0195:.0130)*(.75+.5*h.y)*shape.x;
        float y = q.y-head;
        float above = -y;                       // distance behind the running head
        if(above>0. && above<.42) {
            float rows = 32./shape.x, row = floor(q.y*rows);
            vec3 g = hash3(vec2(row,lane*3.+float(j)));
            float small = size*.46*(1.-above/.42)*(.45+.75*g.x);
            vec2 m = vec2(cx-(g.y-.5)*size*.5,(fract(q.y*rows)-.5)/rows)/max(small,.0002);
            if(g.z<.72) c = glassDrop(c,p,m,alpha*(1.-smoothstep(.80,1.,length(m))));
        }
        vec2 m = vec2(cx,y)/size;
        m.y *= m.y<0.?.62:1.;                   // tapered upward
        m.x *= 1.+.45*max(0.,-m.y);
        c = glassDrop(c,p,m,alpha*(1.-smoothstep(.86,1.,length(m))));
    }
    return c;
}

vec3 candlelight(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[CANDLE];
    float alpha = f.x*boxMask(CANDLE,p);
    if(alpha<.001) return c;
    vec4 r = fxBox[CANDLE-3];
    vec2 at = f.w>.5?.5*(r.xy+r.zw):lightPt;
    float seed = float(shotId)*3.+2.;
    float flick = .55*ramp(f.y*1.7,seed)+.30*ramp(f.y*4.3,seed+5.)+.15*ramp(f.y*9.1,seed+9.);
    // The flame leans, so the pool of light moves a little with it.
    at += vec2(.014*(ramp(f.y*2.1,seed+13.)-.5),.010*(ramp(f.y*2.7,seed+17.)-.5));
    float dist = length((p-at)*aspect);
    float pool = .75*exp(-sq(dist/.52))+.35*exp(-dist/.20);
    float level = (flick-.34)*1.5;
    vec3 warmth = tone(CANDLE,vec3(1.,.62,.27),0);
    vec3 lit = c*(1.+alpha*pool*(1.-.45*shield)*(.20+.95*level)*warmth*1.15);
    return lit+alpha*pool*(1.-.8*shield)*warmth*max(0.,.05+.13*level)*(1.-min(c,vec3(1.)));
}

// ---- Light and colour across the scene.
// Brightness near the borders of slowly moving cells, 0..1.
float lightNet(vec2 p, float time) {
    vec2 cell = floor(p), f = fract(p);
    float first = 9., second = 9.;
    for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++) {
        vec2 g = vec2(float(x),float(y));
        vec3 h = hash3(cell+g);
        vec2 d = g+.5+.40*sin(time*(.6+.5*h.z)+h.xy*TAU)-f;
        float e = length(d);
        if(e<first) { second = first; first = e; } else second = min(second,e);
    }
    return exp(-5.2*(second-first));
}
vec3 caustics(vec3 c, vec2 p, float shield) {
    vec4 f = fx[CAUSTICS];
    float alpha = f.x*boxMask(CAUSTICS,p)*(1.-.75*shield);
    if(alpha<.001) return c;
    // Two drifting cell lattices. Light gathers along the borders where they agree,
    // which leaves the bright net that a moving surface casts.
    vec2 q = p*aspect;
    q += .035*vec2(sin(q.y*9.+f.y*.8),cos(q.x*8.-f.y*.7));
    float one = lightNet(q*5.6/fxShape[CAUSTICS-3].x+float(shotId),f.y*.95), two = lightNet(q*8.3/fxShape[CAUSTICS-3].x+31.7,f.y*1.15);
    float net = 1.25*one*one+.55*two*two+1.4*one*two;
    vec3 tint = mix(vec3(.55,.93,1.),vec3(1.,.93,.74),.55*warm);
    tint = tone(CAUSTICS,tint,0);
    return c+alpha*tint*net*(.055+.50*c)*(1.-.8*min(c,vec3(1.)));
}

vec3 rainbow(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[RAINBOW];
    // It may cross distant hills, and takes a few seconds to gather.
    float alpha = f.x*boxMask(RAINBOW,p)*(1.-shield)*(1.-smoothstep(.34,.60,depth))*smoothstep(-.6,3.2,f.y);
    if(alpha<.001) return c;
    vec4 r = fxBox[RAINBOW-3];
    vec2 size = (r.zw-r.xy)*aspect;
    vec2 d = (p-r.xy)*aspect-vec2(size.x*.5,size.y*1.06);
    float radius = min(size.y*.92,size.x*.52), dist = length(d)/radius;
    float band = (dist-.88)/.115;               // 0 violet inside, 1 red outside
    float arc = smoothstep(-.12,.16,band)*(1.-smoothstep(.84,1.12,band));
    vec3 hue = clamp(vec3(1.5-abs(4.*band-3.7),1.5-abs(4.*band-2.05),1.5-abs(4.*band-.75)),0.,1.);
    hue.r += .45*(1.-smoothstep(.0,.2,band));
    float second = exp(-sq((dist-1.24)/.045))*.10;
    float breathe = .80+.20*ramp(d.x/size.x*3.+f.y*.12,float(shotId));
    float feet = 1.-smoothstep(-.35*radius,-.02*radius,d.y);
    vec3 light = (hue*arc*.46+vec3(second)+.035*(1.-smoothstep(.80,.92,dist)))*breathe*feet;
    return c+alpha*light*(1.-.72*min(c,vec3(1.)));
}

vec3 lensFlare(vec3 c, vec2 p, float shield) {
    vec4 f = fx[FLARE];
    float alpha = f.x*boxMask(FLARE,p)*(1.-.88*shield);
    if(alpha<.001) return c;
    vec2 q = (p-lightPt)*aspect, axis = (vec2(.5)-lightPt)*aspect;
    // A light near the centre still gets a readable string of rings.
    if(length(axis)<.02) axis = vec2(.10,.07);
    axis *= max(1.,.36/length(axis));
    float beat = .88+.12*sin(f.y*.9)+.05*sin(f.y*2.3);
    float dist = length(q);
    vec3 gold = mix(vec3(.84,.92,1.),vec3(1.,.80,.50),warm);
    gold = tone(FLARE,gold,0);
    vec3 light = gold*(.55*exp(-dist/.055)+.20*exp(-dist/.26));
    float ang = atan(q.y,q.x);
    light += gold*.24*exp(-dist/.17)*pow(.5+.5*sin(ang*7.+.25*f.y+.6*sin(ang*3.)),5.);
    light += vec3(.52,.72,1.)*.22*exp(-abs(q.y)/.0032)*exp(-abs(q.x)/.42);
    for(int i=0;i<6;i++) {
        vec3 a = hash3(vec2(float(i)+3.,19.));
        float place = .55+.42*float(i)+.12*a.x+.025*sin(f.y*.5+float(i));
        float r = .020+.055*a.y*a.y+.012*float(i);
        float x = length(q-axis*place)/r;
        float ghost = (1.-smoothstep(.88,1.06,x))*(.35+.65*smoothstep(.45,1.,x));
        vec3 tint = i%3==0?vec3(.45,.95,.72):i%3==1?vec3(1.,.62,.36):vec3(.56,.62,1.);
        tint = tone(FLARE,tint,i%3);
        light += tint*ghost*(.085+.05*a.z);
    }
    float halo = (dist/max(length(axis),.2)-1.9)/.05;
    light += (.5+.5*cos(TAU*(vec3(0.,.33,.67)+halo*.18)))*exp(-halo*halo)*.055;
    return c+alpha*1.1*beat*light*(1.-.8*min(c,vec3(1.)));
}

vec3 passingLight(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[PASSING];
    float alpha = f.x*boxMask(PASSING,p)*(1.-.62*shield);
    if(alpha<.001) return c;
    // One pair of headlamps every 5.2 s: it enters, sweeps across, and leaves.
    float clock = f.y/5.2+.12;
    vec3 a = hash3(vec2(floor(clock),float(shotId)+4.));
    float s = fract(clock)/.62;
    if(s>1.) return c;
    vec2 q = inBox(PASSING,p);
    float x = f.z>0.?q.x:1.-q.x;
    // Near surfaces are swept sooner than far ones, so the beam wraps the space.
    float at = mix(-.55,1.55,s*s*(3.-2.*s))+.16*(depth-.4)+.24*(q.y-.5);
    float beam = exp(-sq((x-at)/.13))+.62*exp(-sq((x-at+.24)/.10));
    beam += .28*exp(-sq((x-at+.1)/.36));
    beam *= .45+.55*smoothstep(.0,.35,q.y)*(1.-.5*smoothstep(.7,1.,q.y));
    float fade = smoothstep(0.,.12,s)*(1.-smoothstep(.88,1.,s));
    vec3 tint = mix(vec3(1.,.93,.80),vec3(.86,.93,1.),step(.6,a.x));
    tint = tone(PASSING,tint,0);
    return c+alpha*fade*beam*tint*(.075+1.35*c)*(1.-.7*min(c,vec3(1.)));
}

vec3 neonGlow(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[NEON];
    float alpha = f.x*boxMask(NEON,p)*(1.-.55*shield);
    if(alpha<.001) return c;
    vec2 q = inBox(NEON,p);
    float swing = .5+.5*sin(f.y*.55+float(shotId));
    // Two signs outside the frame. The pink one has a short, shallow buzz now and then.
    float buzz = 1.-.30*step(.80,ramp(f.y*.9,41.))*step(.5,ramp(f.y*7.,43.));
    float left = exp(-q.x/.46)*(.55+.45*swing)*buzz;
    float right = exp(-(1.-q.x)/.46)*(1.-.45*swing);
    vec3 light = 1.35*(tone(NEON,vec3(1.,.13,.60),0)*left+tone(NEON,vec3(.05,.70,1.),1)*right);
    float luma = dot(c,vec3(.23,.68,.09));
    vec3 lit = c+alpha*light*(.045+.62*luma)*(1.-.62*min(c,vec3(1.)));
    return mix(lit,lit*mix(vec3(1.),.72+.5*light,.45),alpha*.55);
}

vec3 oldFilm(vec3 c, vec2 p, float shield) {
    vec4 f = fx[OLD_FILM];
    float alpha = f.x*boxMask(OLD_FILM,p);
    if(alpha<.001) return c;
    vec2 q = inBox(OLD_FILM,p);
    vec4 r = fxBox[OLD_FILM-3];
    vec2 v = q*(r.zw-r.xy)*aspect;
    float tick = floor(f.y*12.);                // the print advances at 12 pictures a second
    vec3 a = hash3(vec2(tick,float(shotId)+7.));
    float luma = dot(c,vec3(.27,.61,.12));
    vec3 aged = mix(c,vec3(1.08,.95,.72)*luma+vec3(.030,.020,.006),.72);
    aged *= 1.+.045*(ramp(f.y*3.1,3.)-.5)+.022*(a.x-.5);
    aged += .050*(hash3(floor(p*vec2(960.,540.))+tick*vec2(13.1,7.7)).x-.5)*(1.-.5*luma);
    aged *= 1.-.55*smoothstep(.34,.78,length((q-.5)*vec2(1.05,1.)));
    float marks = 1.-.85*shield;
    for(int i=0;i<3;i++) {
        // Long scratches wander for a second or so.
        float hold = floor(f.y*.8+float(i)*.37);
        vec3 b = hash3(vec2(hold,float(i)*7.+3.));
        if(b.z>.55) continue;
        float x = b.x*(r.z-r.x)*aspect.x+.003*sin(f.y*5.+q.y*4.)+.0015*(a.y-.5);
        float broken = .35+.65*step(.35,ramp(q.y*5.+hold,float(i)+tick));
        aged += marks*(b.y<.7?.24:-.22)*exp(-sq((v.x-x)/.0011))*broken;
    }
    for(int i=0;i<5;i++) {
        // Dust sits on single film pictures.
        vec3 b = hash3(vec2(tick*3.1+float(i)*17.,float(shotId)+13.));
        if(b.z>.42) continue;
        vec2 d = v-b.xy*(r.zw-r.xy)*aspect;
        d += .004*vec2(sin(d.y*310.+b.x*9.),cos(d.x*270.));
        aged += marks*(i<2?.30:-.38)*(1.-smoothstep(.55,1.,length(d*vec2(1.,.6+b.x))/(.0025+.006*b.z)));
    }
    return mix(c,max(aged,vec3(0.)),alpha);
}

// ---- Air and floating things.
vec3 smoke(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[SMOKE];
    float alpha = f.x*boxMask(SMOKE,p)*(1.-.86*shield);
    if(alpha<.001) return c;
    vec2 q = inBox(SMOKE,p);
    vec4 r = fxBox[SMOKE-3];
    vec2 v = q*(r.zw-r.xy)*aspect*vec2(3.4,2.1)/fxShape[SMOKE-3].x;
    float grain = 1./sqrt(clamp(r.w-r.y,.2,1.)); // small plumes get finer wisps
    v = v*grain+vec2(-.07*f.z,.30)*f.y+float(shotId)*3.;
    // Fold the noise through itself so the wisps curl instead of sliding.
    vec2 curl = vec2(mist2(v*.9+vec2(3.,.11*f.y)),mist2(v*.9+vec2(41.,7.-.09*f.y)))-.5;
    vec2 fine = vec2(mist2(v*2.3+curl*3.1+17.),mist2(v*2.3+curl*3.1+63.))-.5;
    vec2 w = v+curl*1.9+fine*.75;
    float body = .52*mist2(w*1.5)+.29*mist2(w*3.3+9.)+.13*mist2(w*7.1+21.)+.06*mist2(w*15.);
    float wisp = smoothstep(.36,.78,body);
    float rise = smoothstep(.0,.42,q.y);        // thin out toward the top
    float cover = clamp(1.15*alpha*wisp*rise*(1.-.25*smoothstep(.5,1.,depth)),0.,.88);
    vec3 tint = mix(vec3(.74,.79,.85),vec3(.90,.85,.78),warm);
    tint = tone(SMOKE,tint,0);
    tint *= .74+.40*dot(textureLod(plate,p,6.).rgb,vec3(.33));
    return mix(c,min(tint,vec3(.92)),cover);
}

vec3 confetti(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[CONFETTI];
    float alpha = f.x*boxMask(CONFETTI,p)*(1.-.95*shield);
    if(alpha<.001) return c;
    vec3 a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(CONFETTI,12.5-2.7*float(j));
        vec2 d = drifter(CONFETTI,j,p,vec2(.022*f.z,.150),density,.52,.10,a,b);
        float turn = b.x*TAU+f.y*(1.2+1.6*b.y)*(b.z<.5?-1.:1.), flip = cos(f.y*(3.+3.*b.z)+b.y*TAU);
        vec2 n = mat2(cos(turn),-sin(turn),sin(turn),cos(turn))*d;
        vec2 size = vec2(.0052+.0022*b.x,.0085)*(.72+.30*float(j))*fxShape[CONFETTI-3].x;
        n = abs(n)/vec2(size.x,size.y*max(.14,abs(flip)));
        float hit = 1.-smoothstep(.82,1.14,max(n.x,n.y));
        vec3 tint = b.y<.2?vec3(.98,.28,.36):b.y<.4?vec3(1.,.77,.22):b.y<.6?vec3(.24,.72,.95):b.y<.8?vec3(.40,.84,.48):vec3(.86,.46,.93);
        tint = hue(CONFETTI,tint,b.y);
        tint *= flip>0.?.80+.32*flip:.66;       // the back of the paper is darker
        c = mix(c,tint,hit*alpha*layerGate(j,depth)*.92);
    }
    return c;
}

vec3 hearts(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[HEARTS];
    float alpha = f.x*boxMask(HEARTS,p)*(1.-.95*shield);
    if(alpha<.001) return c;
    vec3 a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(HEARTS,6.8-1.5*float(j));
        vec2 d = drifter(HEARTS,j,p,vec2(.012*f.z,-.070),density,.40,.09,a,b);
        float tilt = .32*sin(f.y*(.7+.5*b.z)+b.x*TAU);
        float r = (.07+.075*b.x)/density*(1.+.05*sin(f.y*3.4+b.y*TAU));
        vec2 n = mat2(cos(tilt),-sin(tilt),sin(tilt),cos(tilt))*d/r;
        n.y = -n.y;
        // Distance to a heart drawn from two circles and a point.
        vec2 m = vec2(abs(n.x),n.y+1.02)*.56;
        float away = m.x+m.y>1. ? length(m-vec2(.25,.75))-.3535534
            : sqrt(min(dot(m-vec2(0.,1.),m-vec2(0.,1.)),sq(length(vec2(.5)*max(m.x+m.y,0.)-m))))*sign(m.x-m.y);
        float inside = 1.-smoothstep(-.035,.035,away);
        float glow = exp(-max(0.,length(n)-.8)*3.2);
        vec3 tint = hue(HEARTS,mix(vec3(1.,.27,.42),vec3(1.,.62,.72),b.y),b.y);
        vec3 fill = tint*(.82+.26*n.y)+.42*exp(-dot(n-vec2(-.40,.36),n-vec2(-.40,.36))/.045);
        float edge = 1.-smoothstep(.24,.34,length(d)*density);
        float vis = layerGate(j,depth)*alpha*edge;
        c = mix(c,fill,vis*inside*.74);
        c += vis*(1.-inside)*glow*tint*.10*(1.-min(c,vec3(1.)));
    }
    return c;
}

vec3 dandelion(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[DANDELION];
    float alpha = f.x*boxMask(DANDELION,p)*(1.-.95*shield);
    if(alpha<.001) return c;
    vec3 a, b;
    for(int j=0;j<3;j++) {
        float density = lattice(DANDELION,6.4-1.35*float(j));
        vec2 d = drifter(DANDELION,j,p,vec2(.052*f.z,-.004),density,.40,.08,a,b);
        float tilt = .38*f.z+.30*sin(f.y*(.6+.5*b.z)+b.x*TAU);
        float r = (.085+.065*b.x)/density;
        vec2 n = mat2(cos(tilt),-sin(tilt),sin(tilt),cos(tilt))*d/r;
        if(length(n)>2.) continue;
        // Parachute of fine hairs above a thin stalk and one seed.
        vec2 crown = n-vec2(0.,.12);
        float len = length(crown), ang = atan(crown.x,-crown.y);
        float px = 1./(r*1080.);                // one picture row in seed units
        float hairs = 0.;
        if(abs(ang)<1.45) {
            float slot = abs(fract((ang/1.45*.5+.5)*13.)-.5)*2.9/13.*len;
            float reach = .82+.16*sin(ang*9.+b.y*7.);
            hairs = exp(-sq(slot/max(.028,px)))*(1.-smoothstep(reach-.12,reach,len));
            hairs += .20*(1.-smoothstep(.2,reach,len));
            hairs += .55*exp(-sq((len-reach)/.07))*exp(-sq(slot/.07));
        }
        float stalk = exp(-sq(n.x/max(.022,px)))*step(.10,n.y)*(1.-step(.92,n.y));
        float seed = 1.-smoothstep(.7,1.2,length((n-vec2(0.,.98))/vec2(.055,.15)));
        float vis = alpha*layerGate(j,depth);
        c = mix(c,vec3(1.,.985,.94),vis*clamp(.85*hairs+.55*stalk,0.,.92));
        c = mix(c,vec3(.36,.24,.14),vis*seed*.85);
    }
    return c;
}

vec3 skyLanterns(vec3 c, vec2 p, float depth, float shield) {
    vec4 f = fx[LANTERNS];
    float alpha = f.x*boxMask(LANTERNS,p)*(1.-shield)*(1.-smoothstep(.42,.68,depth));
    if(alpha<.001) return c;
    vec3 a, b;
    for(int j=0;j<3;j++) {
        // Farther lanterns are smaller, dimmer and slower.
        float density = lattice(LANTERNS,10.5-2.9*float(j));
        vec2 d = drifter(LANTERNS,j,p,vec2(.007*f.z,-.030),density,.30,.05,a,b);
        float r = (.105+.055*b.x)/density;
        float tilt = .10*sin(f.y*.7+b.y*TAU);
        vec2 n = mat2(cos(tilt),-sin(tilt),sin(tilt),cos(tilt))*d/r;
        // Paper body: domed top, narrower open mouth.
        float wide = .74-.20*smoothstep(-.2,1.,n.y);
        float body = (1.-smoothstep(wide-.10,wide+.04,abs(n.x)))*(1.-smoothstep(.90,1.02,n.y));
        body *= 1.-smoothstep(.92,1.06,length(vec2(n.x/.80,min(0.,n.y+.12)/.92)));
        float flick = .84+.16*sin(f.y*(3.+2.*b.z)+b.x*TAU);
        float fire = exp(-dot((n-vec2(0.,.72))*vec2(1.1,.75),(n-vec2(0.,.72))*vec2(1.1,.75))/.42);
        vec3 deep = .72*hue(LANTERNS,vec3(.80,.27,.07)/.72,b.y), bright = hue(LANTERNS,vec3(1.,.66,.25),b.y);
        vec3 paper = mix(deep,bright,clamp(.25+fire,0.,1.))+vec3(.55,.44,.20)*fire;
        float dim = (.62+.19*float(j))*flick;
        c = mix(c,paper*dim,alpha*body*.94);
        float edge = 1.-smoothstep(.26,.36,length(d)*density);
        c += alpha*edge*(1.-body)*hue(LANTERNS,vec3(1.,.52,.18),b.y)*.24*dim*exp(-length(n)*1.15)*(1.-min(c,vec3(1.)));
    }
    return c;
}

// Rising air bends the distance. Near objects and people hold still.
vec2 heatHaze(vec2 p, float shield) {
    vec4 f = fx[HEAT_HAZE];
    vec2 q = p*aspect;
    float a = mist2(vec2(q.x*20.,q.y*32.+f.y*6.5))-.5;
    float b = mist2(vec2(q.x*46.+60.,q.y*70.+f.y*13.))-.5;
    float calm = 1.-.85*smoothstep(.30,.75,sampleDepth(p));
    return f.x*boxMask(HEAT_HAZE,p)*(1.-shield)*calm*vec2(.0062*a+.0030*b,.0040*b);
}
