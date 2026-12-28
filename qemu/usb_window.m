// Zero's virtual display. stdin carries length-prefixed guest PNGs and
// stdout carries events from this view only. No global input monitoring.
#import <Cocoa/Cocoa.h>
#include <arpa/inet.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>

enum { Width = 1272, Height = 1696, FrameLimit = 12 * 1024 * 1024 };

// These are guest protocol values, independent of menu position.
enum { InitialCable = 3 };
static const struct {
    int code;
    NSString * __unsafe_unretained label;
} cableModes[] = {
    {0, @"Disconnected"},
    {1, @"Power only"},
    {3, @"Data host"},
    {4, @"Moisture detected"},
};
enum { CableCount = sizeof cableModes / sizeof cableModes[0] };

static NSString *cableTitle(NSInteger code) {
    for (int i = 0; i < CableCount; ++i)
        if (cableModes[i].code == code)
            return [@"Zero — " stringByAppendingString:cableModes[i].label];
    return nil;
}

static NSRect pageRect(NSRect bounds) {
    CGFloat scale = MIN(bounds.size.width / Width, bounds.size.height / Height);
    CGFloat w = scale * Width, h = scale * Height;
    return NSMakeRect(NSMidX(bounds) - w / 2, NSMidY(bounds) - h / 2, w, h);
}

// AppKit uses a bottom-left origin. The guest uses top-left pixel indices.
static NSPoint guestPoint(NSRect page, NSPoint p) {
    CGFloat x = floor((p.x - NSMinX(page)) * Width / page.size.width);
    CGFloat y = floor((NSMaxY(page) - p.y) * Height / page.size.height);
    return NSMakePoint(MAX(0, MIN(Width - 1, x)), MAX(0, MIN(Height - 1, y)));
}

static int guestKey(unichar c) {
    switch (c) {
        case NSLeftArrowFunctionKey:
        case NSUpArrowFunctionKey: return 'p';
        case NSRightArrowFunctionKey:
        case NSDownArrowFunctionKey: return 'n';
        default: return c >= 1 && c <= 126 ? c : 0;
    }
}

static uint32_t big32(const uint8_t *p) {
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

// 1 frame, 0 clean EOF, -1 truncated or invalid input. Check dimensions
// before decoding. QMP may encode the grayscale display as an RGB PNG.
static int readFrame(FILE *source, NSBitmapImageRep **result) {
    uint8_t header[4];
    size_t n = fread(header, 1, sizeof header, source);
    if (!n && feof(source)) return 0;
    if (n != sizeof header) return -1;
    uint32_t length = big32(header);
    if (length < 45 || length > FrameLimit) return -1;
    NSMutableData *png = [NSMutableData dataWithLength:length];
    if (fread(png.mutableBytes, 1, length, source) != length) return -1;
    const uint8_t *p = png.bytes;
    if (memcmp(p, "\x89PNG\r\n\x1a\n\0\0\0\rIHDR", 16) ||
        big32(p + 16) != Width || big32(p + 20) != Height ||
        memcmp(p + length - 12, "\0\0\0\0IEND\xae\x42\x60\x82", 12)) return -1;
    NSBitmapImageRep *frame = [[NSBitmapImageRep alloc] initWithData:png];
    if (frame.pixelsWide != Width || frame.pixelsHigh != Height) return -1;
    *result = frame;
    return 1;
}

static void sendEvent(const char *format, ...) {
    va_list args;
    va_start(args, format);
    int sent = vfprintf(stdout, format, args);
    va_end(args);
    if (sent < 0 || fflush(stdout) == EOF) {
        dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
    }
}

@interface PageView : NSView
@property(strong) NSBitmapImageRep *frameImage;
@end

@implementation PageView {
    NSPoint _down;
    BOOL _tracking;
}
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }
- (BOOL)isOpaque { return YES; }
- (void)drawRect:(NSRect)dirtyRect {
    [NSColor.whiteColor setFill];
    NSRectFill(self.bounds);
    NSGraphicsContext.currentContext.imageInterpolation = NSImageInterpolationHigh;
    [self.frameImage drawInRect:pageRect(self.bounds)];
}
- (void)resetCursorRects {
    [self addCursorRect:self.bounds cursor:NSCursor.arrowCursor];
}
- (void)mouseDown:(NSEvent *)event {
    NSRect page = pageRect(self.bounds);
    NSPoint point = [self convertPoint:event.locationInWindow fromView:nil];
    _tracking = self.frameImage && NSPointInRect(point, page);
    if (_tracking) _down = guestPoint(page, point);
}
- (void)mouseUp:(NSEvent *)event {
    if (!_tracking) return;
    _tracking = NO;
    NSRect page = pageRect(self.bounds);
    if (NSIsEmptyRect(page)) return;
    NSPoint end = guestPoint(page, [self convertPoint:event.locationInWindow fromView:nil]);
    if (fabs(_down.x - end.x) <= 8 && fabs(_down.y - end.y) <= 8)
        sendEvent("tap %d %d\n", (int)end.x, (int)end.y);
    else
        sendEvent("drag %d %d %d %d\n", (int)_down.x, (int)_down.y, (int)end.x, (int)end.y);
}
- (void)keyDown:(NSEvent *)event {
    if (!self.frameImage || event.modifierFlags & (NSEventModifierFlagCommand |
            NSEventModifierFlagControl | NSEventModifierFlagOption)) return;
    NSString *text = event.characters;
    if (text.length != 1) return;
    int key = guestKey([text characterAtIndex:0]);
    if (key) sendEvent("key %d\n", key);
}
@end

@interface Display : NSObject <NSApplicationDelegate>
@property(strong) NSWindow *window;
@end

@implementation Display
- (void)chooseCable:(NSMenuItem *)item {
    NSString *title = cableTitle(item.tag);
    if (!title || item.state == NSControlStateValueOn) return;
    for (NSMenuItem *choice in item.menu.itemArray)
        choice.state = choice == item ? NSControlStateValueOn : NSControlStateValueOff;
    self.window.title = title;
    sendEvent("cable %d\n", (int)item.tag);
}
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    NSMenu *menu = [NSMenu new];
    NSMenuItem *item = [menu addItemWithTitle:@"Zero" action:NULL keyEquivalent:@""];
    item.submenu = [[NSMenu alloc] initWithTitle:@"Zero"];
    [item.submenu addItemWithTitle:@"Quit Zero" action:@selector(terminate:) keyEquivalent:@"q"];
    NSMenuItem *usb = [menu addItemWithTitle:@"Simulated USB" action:NULL keyEquivalent:@""];
    usb.submenu = [[NSMenu alloc] initWithTitle:usb.title];
    for (int i = 0; i < CableCount; ++i) {
        NSMenuItem *choice = [usb.submenu addItemWithTitle:cableModes[i].label
            action:@selector(chooseCable:) keyEquivalent:@""];
        choice.target = self;
        choice.tag = cableModes[i].code;
        choice.state = choice.tag == InitialCable ? NSControlStateValueOn : NSControlStateValueOff;
    }
    NSApp.mainMenu = menu;

    NSSize screen = NSScreen.mainScreen.visibleFrame.size;
    CGFloat unit = floor(MIN(screen.height * 0.70 / 4, screen.width * 0.85 / 3));
    NSRect bounds = NSMakeRect(0, 0, 3 * unit, 4 * unit);
    self.window = [[NSWindow alloc] initWithContentRect:bounds
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                  NSWindowStyleMaskResizable | NSWindowStyleMaskMiniaturizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.releasedWhenClosed = NO;
    self.window.title = cableTitle(InitialCable);
    self.window.contentAspectRatio = NSMakeSize(3, 4);
    self.window.contentMinSize = NSMakeSize(240, 320);
    PageView *view = [[PageView alloc] initWithFrame:bounds];
    self.window.contentView = view;
    [self.window makeFirstResponder:view];
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    if (@available(macOS 14.0, *)) [NSApp activate];
    else [NSApp activateIgnoringOtherApps:YES];

    // Blocking stdin never stalls event handling. One pending image at
    // most, even when the window is busy resizing or the reader is fast.
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        for (;;) @autoreleasepool {
            NSBitmapImageRep *image = nil;
            int status = readFrame(stdin, &image);
            if (status != 1) {
                if (status < 0) fputs("Zero received an invalid display frame\n", stderr);
                dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
                break;
            }
            dispatch_sync(dispatch_get_main_queue(), ^{
                view.frameImage = image;
                view.needsDisplay = YES;
            });
        }
    });
}
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { return YES; }
- (void)applicationWillTerminate:(NSNotification *)notification { sendEvent("close\n"); }
@end

// Exercise geometry and the real frame reader without starting NSApplication.
static BOOL rejected(void *bytes, size_t length) {
    FILE *stream = fmemopen(bytes, length, "r");
    if (!stream) return NO;
    NSBitmapImageRep *decoded = nil;
    BOOL ok = readFrame(stream, &decoded) == -1 && !decoded;
    fclose(stream);
    return ok;
}

static int selfTest(void) {
    // Check every menu tag and its window title without initializing AppKit menus.
    if (CableCount != 4 || InitialCable != 3 || cableTitle(-1) || cableTitle(2) || cableTitle(5) ||
        ![cableTitle(0) isEqualToString:@"Zero — Disconnected"] ||
        ![cableTitle(1) isEqualToString:@"Zero — Power only"] ||
        ![cableTitle(3) isEqualToString:@"Zero — Data host"] ||
        ![cableTitle(4) isEqualToString:@"Zero — Moisture detected"]) return 1;
    NSRect page = pageRect(NSMakeRect(0, 0, 720, 848));
    if (!NSEqualRects(page, NSMakeRect(42, 0, 636, 848)) ||
        !NSEqualPoints(guestPoint(page, NSMakePoint(42, 848)), NSZeroPoint) ||
        !NSEqualPoints(guestPoint(page, NSMakePoint(394, 434)), NSMakePoint(704, 828)) ||
        !NSEqualPoints(guestPoint(page, NSMakePoint(730, -1)), NSMakePoint(1271, 1695)) ||
        guestKey(NSLeftArrowFunctionKey) != 'p' || guestKey(NSRightArrowFunctionKey) != 'n' ||
        guestKey(NSUpArrowFunctionKey) != 'p' || guestKey(NSDownArrowFunctionKey) != 'n' ||
        guestKey('U') != 85 || guestKey(0) || guestKey(127)) return 1;
    NSBitmapImageRep *sample = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
        pixelsWide:Width pixelsHigh:Height bitsPerSample:8 samplesPerPixel:1 hasAlpha:NO
        isPlanar:NO colorSpaceName:NSDeviceWhiteColorSpace bytesPerRow:Width bitsPerPixel:8];
    if (!sample) return 1;
    memset(sample.bitmapData, 0x55, Width * Height);
    NSData *png = [sample representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    if (!png.length) return 1;
    uint32_t prefix = htonl((uint32_t)png.length);
    NSMutableData *wire = [NSMutableData data];
    for (int i = 0; i < 2; ++i) {
        [wire appendBytes:&prefix length:4];
        [wire appendData:png];
    }
    FILE *stream = fmemopen(wire.mutableBytes, wire.length, "r");
    if (!stream) return 1;
    NSBitmapImageRep *decoded = nil;
    BOOL ok = readFrame(stream, &decoded) == 1 && readFrame(stream, &decoded) == 1 &&
              readFrame(stream, &decoded) == 0;
    fclose(stream);
    uint32_t large = htonl(FrameLimit + 1), empty = 0;
    uint8_t *bytes = wire.mutableBytes;
    if (!ok || !rejected(&large, 4) || !rejected(&empty, 4) ||
        !rejected(bytes, 3) || !rejected(bytes, 4 + png.length - 1)) return 1;
    bytes[4 + 19] ^= 1; // Wrong width.
    if (!rejected(bytes, wire.length)) return 1;
    bytes[4 + 19] ^= 1;
    bytes[4 + png.length - 1] ^= 1; // Broken IEND.
    return rejected(bytes, wire.length) ? 0 : 1;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "--self-test")) return selfTest();
        if (argc != 1) return 2;
        signal(SIGPIPE, SIG_IGN);
        NSApplication *app = NSApplication.sharedApplication;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        __attribute__((objc_precise_lifetime)) Display *display = [Display new];
        app.delegate = display;
        [app run];
    }
    return 0;
}
