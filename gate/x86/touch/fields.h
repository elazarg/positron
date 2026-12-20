/* Local typography. A cell writes each pixel in its final color. */
enum { PANEL=0x0a2030, BLUE=0x69e2f4, WHITE=0xe1f5ff, GREEN=0x70f5bf,
       SUB=0x8db0c6, AMBER=0xffca75, RED=0xff8e7e, EDGE=0x25495c };
static void cells(int x,int y,int k,u32 fg,const char *s,int width) {
    for (int j=0; j<width; j++,x+=6*k) {
        u8 ch=*s ? *s++ : ' ';
        for (int a=0;a<7;a++) for (int b=0;b<6;b++) {
            color(b<5 && (font[ch*7+a] & (16>>b)) ? fg : PANEL);
            rect(x+b*k,y+a*k,k,k);
        }
    }
}
static void label(int x,int y,u32 fg,const char *s) {
    int n=0;
    while (s[n]) n++;
    cells(x,y,1,fg,s,n);
}
static void number_at(int x,int y,int scale,int width,u32 fg,u32 value) {
    char digits[11];
    if (width>10) return;
    digits[width]=0;
    for (int i=width-1;i>=0;i--) {
        digits[i]='0'+value%10;
        value/=10;
        if (!value) { while (i) digits[--i]=' '; break; }
    }
    if (value) for (int i=0;i<width;i++) digits[i]='#';
    cells(x,y,scale,fg,digits,width);
}

/* Share the log space with a short key guide until the first event. */
static void activity_panel(int events) {
    cells(29,396,2,WHITE,events ? "ACTIVITY" : "SHORTCUTS",9);
    if (events) return;
    static const char keys[][9]={"ESC","TAB","0","F2"};
    static const char help[][42]={"OPEN OR CLOSE PRIVATE TYPING","SWITCH MAP AND STATS",
        "CLEAR THE SELECTED DEVICE","PAIRING RECOVERY / SHOWS A PRIVATE KEY"};
    for (int i=0;i<4;i++) {
        int y=431+18*i;
        label(29,y,BLUE,keys[i]);
        label(102,y,SUB,help[i]);
    }
}

/* Each command updates one retained field. No coordinates or colors on
 * the text channel. Validate the entire transaction before applying it. */
enum { NOW, NEXT, DETAIL, FIRST, SECOND, THIRD, LOG, ROWS=LOG+4 };
static char fields[ROWS][96];
static u32 edits;
static void paint_field(int id) {
    char *s=fields[id];
    int n=0;
    while (s[n]) n++;
    if (id==NOW || id==NEXT) {
        int y=id==NOW ? 85 : 178, k=n<=44 ? 2 : 1, width=44/k;
        int split=n;
        if (n>width) {
            split=width;
            while (split>n-width-1 && s[split]!=' ') split--;
            if (split<=0 || s[split]!=' ') split=width;
        }
        char save=s[split];
        s[split]=0;
        cells(660,y,k,WHITE,s,width);
        s[split]=save;
        cells(660,y+16,k,WHITE,s+split+(save==' '),width);
        color(PANEL);
        rect(660,y+7*k,264,16-7*k);
        rect(660,y+16+7*k,264,16-7*k);
    } else if (id==DETAIL) cells(660,126,1,SUB,s,44);
    else if (id<LOG) {
        int y=282+75*(id-FIRST);
        if (id==THIRD) { color(PANEL); rect(660,428,264,58); }
        u32 tone=*s=='+' ? GREEN : *s=='?' ? AMBER : RED;
        color(tone);
        rect(660,y+1,5,5);
        cells(671,y,1,tone,*s=='+' ? "CONFIRMED" : *s=='?' ? "UNCERTAIN" : "FAULT",16);
        int sep=1;
        while (s[sep]!='|') sep++;
        s[sep]=0;
        int k=sep<=23 ? 2 : 1;
        cells(660,y+15,k,WHITE,s+1,44/k);
        if (k==1) { color(PANEL); rect(660,y+22,264,7); }
        s[sep]='|';
        cells(660,y+38,1,SUB,s+sep+1,44);
    } else {
        if (id==LOG) activity_panel(1);
        int y=431+18*(id-LOG);
        char stamp[9];
        copy((u8 *)stamp,(u8 *)s,8);
        stamp[8]=0;
        cells(29,y,1,SUB,stamp,8);
        color(*s ? GREEN : PANEL);
        rect(88,y+1,5,5);
        cells(102,y,1,id==LOG ? WHITE : SUB,*s ? s+9 : "",52);
    }
}
static int prefix(const u8 *s,u32 n,const char *key) {
    for (u32 i=0;key[i];i++) if (i>=n || key[i]!=s[i]) return 0;
    return 1;
}
static int text_batch(const u8 *p,u32 n,int apply) {
    u32 dirty=0;
    while (n) {
        int id=prefix(p,n,"NOW ") ? NOW : prefix(p,n,"NEXT ") ? NEXT :
               prefix(p,n,"DETAIL ") ? DETAIL : prefix(p,n,"LOG ") ? LOG : -1;
        if (n>=3 && p[0]=='B' && p[1]>='1' && p[1]<='3' && p[2]==' ') id=FIRST+p[1]-'1';
        if (id<0) return -1;
        u32 skip=id==NEXT ? 5 : id==DETAIL ? 7 : id>=FIRST && id<LOG ? 3 : 4;
        p+=skip;
        n-=skip;
        u32 len=0;
        while (len<n && p[len]!='\n') {
            if (p[len]<32 || p[len]>126) return -1;
            len++;
        }
        if (!len || len>=96 || (id<=NEXT && len>88) || (id==DETAIL && len>44)) return -1;
        if (id>=FIRST && id<LOG) {
            u32 sep=1;
            while (sep<len && p[sep]!='|') sep++;
            if ((*p!='+' && *p!='?' && *p!='!') || sep<2 || sep>45 || sep>=len || len-sep>45) return -1;
        }
        if (id==LOG && (len<10 || len>61 || p[8]!=' ')) return -1;
        if (apply) {
            if (id==LOG) {
                for (int j=ROWS-1;j>LOG;j--) copy((u8 *)fields[j],(u8 *)fields[j-1],96);
                dirty|=15u<<LOG;
            }
            copy((u8 *)fields[id],p,len);
            fields[id][len]=0;
            dirty|=1u<<id;
        }
        u32 used=len+(len<n);
        p+=used;
        n-=used;
    }
    if (apply==1) for (int j=0;j<ROWS;j++) if (dirty & (1u<<j)) paint_field(j);
    return 0;
}
