/* Run the exact wired driver against a synthetic xHCI and the receiver's
 * three Microsoft ABI helpers. Check the unrelated ports on every call. */
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define ABI __attribute__((ms_abi))
typedef uint32_t u32;
typedef uint64_t u64;
extern unsigned char station[];
extern ABI u32 wired(u64,u32,u32 *);
#define AT(type,offset) (*(type *)(station+(offset)))
#define PORT(n) host[256+4*((n)-1)]
#define BUSY AT(unsigned char,0x2ef024)
#define RESULT AT(u32,0x2f8050)
#define PENDING AT(u32,0x2f8054)
#define CONSUMED AT(u32,0x2f8028)
static u32 host[512],bells[4],state[16];
static unsigned waits, commands, requested, resets, changed, fail, id;
static unsigned expected=5;
static u32 before[33];

static void unchanged(void) {
    for (unsigned i=1;i<=32;i++) if (i!=expected) assert(PORT(i)==before[i]);
    assert(!bells[0] && !bells[1]);
}
ABI void wait_mock(u64 ticks) {
    unchanged();
    assert(BUSY);
    waits++;
    if (ticks==100) {
        if (changed) PORT(expected)=changed;
    } else if (ticks==80) {
        assert(PORT(expected)==0x210);
        resets++;
        PORT(expected)=fail==4 ? 0xae1 : 0xa03;
    } else assert(ticks==10);
}
ABI int command_mock(u32 op) {
    unchanged();
    assert(BUSY);
    commands++;
    PENDING=0;
    if (op==9) return fail!=5;
    if (op==10) return fail!=13;
    assert(op==11 || op==12);
    assert(((AT(u32,0x2f1004+AT(u32,0x2e7000))>>16)&255)==expected);
    return 1;
}
ABI int descriptor_mock(u32 setup,u32 n) {
    static const unsigned char config[]={
        9,2,34,0,1,1,0,0x80,50, 9,4,0,0,1,3,1,2,0,
        9,33,0x11,1,0,1,34,50,0, 7,5,0x81,3,4,0,10
    };
    unchanged();
    requested++;
    unsigned char *buf=station+0x6fc000;
    if (setup==0x01000680) {
        assert(n==8 || n==18);
        buf[0]=18;
        buf[1]=1;
        buf[7]=8;
        if (n==18) memcpy(buf+8,&id,4);
    } else if (setup==0x02000680) {
        assert(n==9 || n==sizeof(config));
        memcpy(buf,config,n);
        if (fail==8) buf[16]=1;
    } else assert(!n && (setup==0x10900 || setup==0xb21));
    return 1;
}
static u32 call(u32 op) {
    for (unsigned i=1;i<=32;i++) before[i]=PORT(i);
    u32 data=wired((u64)station,op,state);
    unchanged();
    return data;
}
static void initial(u32 port) {
    expected=5;
    memset(station+0x10000,0,0x6f0000);
    memset(host,0,sizeof(host));
    memset(bells,0,sizeof(bells));
    memset(state,0,sizeof(state));
    id=0xc077046d;
    waits=commands=requested=resets=changed=fail=0;
    AT(u32,0x1208c)=0xa36d8086;
    AT(u64,0x12128)=1;
    AT(u32,0x2e7000)=32;
    AT(u32,0x2e7004)=1;
    AT(u64,0x2e7008)=(u64)bells;
    AT(u64,0x2e7018)=(u64)host;
    AT(unsigned char,0x2e6006)=14;
    AT(u32,0x2e7058)=0x10000002;
    PORT(1)=0x1003;
    PORT(5)=port;
    PORT(7)=0x6e1;
    PORT(14)=0x603;
}

static void event(unsigned index,u64 td,u32 status,u32 flags) {
    unsigned at=0x2ee000+16*index;
    assert(index<256);
    AT(u64,at)=td;
    AT(u32,at+8)=status;
    AT(u32,at+12)=flags;
}

static void short_packets(void) {
    /* drive_event() signals 2 for both errors and short transfers. The
     * driver must find a completion for the currently queued descriptor. */
    enum { SHORT=13<<24, MOUSE=0x02038000 };
    enum { DIRECT,WRAPPED,TOO_SHORT,BAD_STATUS,OTHER_TD,OTHER_SLOT,OTHER_EP,
           OTHER_TYPE,MISSING };
    for (unsigned test=DIRECT;test<=MISSING;test++) {
        initial(0xae1);
        assert(!call(1) && state[0]==2 && state[6]==4);
        RESULT=1;
        assert(call(2)==0x80000000 && state[3]==1 && state[9]==1);
        u64 td=(u64)station+0x2f6000+16*state[9];
        CONSUMED=257;
        if (test==DIRECT) event(0,td,SHORT+1,MOUSE);
        if (test==WRAPPED) {
            event(0,td-16,SHORT+2,MOUSE);  /* different descriptor */
            event(255,td,SHORT+1,MOUSE^1); /* previous cycle */
        }
        if (test==TOO_SHORT || test==BAD_STATUS) {
            event(255,td,SHORT+1,MOUSE^1); /* never prefer a stale success */
            event(0,td,test==TOO_SHORT ? SHORT+2 : (4<<24),MOUSE);
        }
        if (test==OTHER_TD) event(0,td-16,SHORT+1,MOUSE);
        if (test==OTHER_SLOT) event(0,td,SHORT+1,MOUSE^(3<<24));
        if (test==OTHER_EP) event(0,td,SHORT+1,MOUSE^(2<<16));
        if (test==OTHER_TYPE) event(0,td,SHORT+1,MOUSE^(1<<10));
        RESULT=2;
        AT(u32,0x6fd000)=0xff06fe81;
        bells[2]=0;
        if (test==DIRECT || test==WRAPPED) {
            assert(call(2)==0x8006fe01 && state[3]==2 && state[9]==2);
            assert(!RESULT && PENDING==3 && BUSY && bells[2]==3);
            assert(!call(2) && state[3]==2);
            assert(!call(0) && !BUSY);
        } else {
            assert(!call(2) && state[0]==12 && state[3]==1);
            assert(!PENDING && !BUSY && !bells[2]);
        }
    }
}

static void sockets(void) {
    /* Try every candidate at both context sizes, including bit 31.
     * Even an implausible low-speed reading on port 14 must be ignored. */
    for (unsigned port=1;port<=32;port++) {
        initial(0);
        AT(unsigned char,0x2e705b)=32;
        AT(u32,0x2e7000)=port&1 ? 32 : 64;
        PORT(port)=port&1 ? 0xae1 : 0xa03;
        if (port==14) {
            expected=0;
            assert(!call(1) && state[0]==1 && !state[4] && !waits);
        } else {
            expected=port;
            assert(!call(1) && state[0]==2 && state[1]==port && state[2]==id);
            assert(resets==1 && !call(2));
            PORT(port)=0;
            assert(!call(2) && state[0]==11 && !BUSY);
            expected=port==5 ? 3 : 5;
            PORT(expected)=0xae1;
            assert(!call(1) && state[0]==2 && state[1]==expected && resets==2);
        }
        assert(!call(0) && !BUSY);
    }
    initial(0xae1);
    expected=0;
    PORT(3)=0xa03;
    assert(!call(1) && state[0]==1 && state[4]==0x14);
    assert(!call(2) && !waits && !resets && !requested && !commands);
    PORT(5)=0;
    expected=3;
    assert(!call(2) && state[0]==2 && state[1]==3 && resets==1);
    assert(!call(0) && !BUSY);
    initial(0);
    expected=0;
    PORT(17)=0xae1;
    assert(!call(1) && !call(2) && state[0]==1 && !waits);
}
int main(int argc,char **argv) {
    short_packets();
    if (argc==2 && !strcmp(argv[1],"--sockets")) sockets();
    /* Enabled and disabled mouse, including the live three-port snapshot. */
    for (int enabled=0;enabled<2;enabled++) {
        initial(enabled ? 0xa03 : 0xae1);
        assert(!call(1) && state[0]==2 && state[1]==5 && state[2]==id);
        assert(resets==1 && commands==3 && requested==6 && BUSY && bells[2]==3);
        assert(PENDING==3 && !call(2));
        for (unsigned i=0;i<600;i++) {
            RESULT=1;
            AT(u32,0x6fd000)=0x8806fe01;
            assert(call(2)==0x8006fe01 && state[3]==i+1 && !RESULT);
        }
        if (enabled) {
            PORT(5)=0;
            assert(!call(2) && state[0]==11);
        } else assert(!call(0) && !state[0]);
        assert(!BUSY && !PENDING);
        PORT(5)=0xae1;
        assert(!call(1) && state[0]==2 && !state[3]);
        fail=13;
        assert(!call(0) && state[0]==13 && BUSY);
    }
    /* Missing, unknown, full speed, high speed and resetting. */
    const u32 skip[]={0,0x201,0x603,0xe01,0xa11};
    for (unsigned i=0;i<sizeof(skip)/sizeof(*skip);i++) {
        initial(skip[i]);
        assert(!call(1) && state[0]==1 && !call(2));
        assert(!waits && !commands && !requested && !resets && PORT(5)==skip[i]);
        PORT(5)=0xae1;
        assert(!call(2) && state[0]==2);
    }
    initial(0xae1);
    changed=0x603;
    assert(!call(1) && state[0]==4 && !BUSY && !resets && !commands);
    initial(0xae1);
    fail=4;
    assert(!call(1) && state[0]==4 && !BUSY && !commands);
    initial(0xae1);
    id=0x12345678;
    assert(!call(1) && state[0]==7 && !BUSY && requested==2 && !bells[2]);
    initial(0xae1);
    fail=8;
    assert(!call(1) && state[0]==8 && !BUSY && !bells[2]);
    initial(0xae1);
    fail=5;
    assert(!call(1) && state[0]==13 && BUSY);
    initial(0xae1);
    PENDING=3;
    assert(!call(1) && state[0]==3 && !BUSY && !waits);
    initial(0xae1);
    AT(u32,0x1208c)=0x000d1b36;
    assert(!call(1) && state[0]==3 && !BUSY && !waits);
}
