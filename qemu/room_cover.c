// Mac host only. Scale embedded raster covers and make monochrome jacket art
// for titles without one. The guest reads eight strips of packed pixels.
#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define W 288
#define H 384
#define S 2
static uint8_t pixels[H * S][W * S];
static CGContextRef ctx;
static unsigned seed;
static double rnd(double range) {
    seed = 1664525u * seed + 1013904223u;
    return (seed >> 8) * (range / 16777216.);
}
static void color(double g) { CGContextSetGrayFillColor(ctx, g / 255., 1); }
static void box(double x, double y, double w, double h, int g) {
    color(g);
    CGContextFillRect(ctx, CGRectMake(x, y, w, h));
}
static void oval(double x, double y, double a, double b, int g) {
    color(g);
    CGContextFillEllipseInRect(ctx, CGRectMake(x - a, y - b, a * 2, b * 2));
}
static void stroke(double x, double y, double u, double v, double t, int g) {
    CGContextSetGrayStrokeColor(ctx, g / 255., 1);
    CGContextSetLineWidth(ctx, t);
    CGContextMoveToPoint(ctx, x, y);
    CGContextAddLineToPoint(ctx, u, v);
    CGContextStrokePath(ctx);
}
static void tri(double x, double y, double u, double v, double a, double b, int g) {
    color(g);
    CGContextMoveToPoint(ctx, x, y);
    CGContextAddLineToPoint(ctx, u, v);
    CGContextAddLineToPoint(ctx, a, b);
    CGContextClosePath(ctx);
    CGContextFillPath(ctx);
}
static void tree(double x, double y, double h, int g) {
    stroke(x, y, x, y - h, 1.7, g);
    for (int i = 1; i < 2 * h; i++) {
        double w = (.06 + rnd(.12)) * i * .5;
        stroke(x, y - h + i * .48, x + (i % 2 ? w : -w), y - h + i * .48 + h * .08, 1, g);
    }
}
static void hills(double base, double phase, int g) {
    double r = 0;
    for (int x = 0; x < W; x++) {
        r = fmin(5, fmax(-5, r + rnd(3) - 1.5));
        double y = base + sin(x * .023 + phase) * 24 + sin(x * .05 + phase) * 8 + r;
        box(x, y, 1, H - y, g);
        if (g > 70 && rnd(4) < 1)
            stroke(x, y, x + 8, y + 14, .6, g + 18);
    }
}
static void birds(int x, int y) {
    for (int i = 0; i < 5; i++) {
        double a = x + rnd(69), b = y + rnd(50), w = 4 + rnd(7);
        tri(a - w, b - 3, a, b + 2, a, b, 23);
        tri(a, b, a + w, b - 5, a, b + 2, 23);
    }
}
static void lighthouse(void) {
    box(0, 0, W, H, 205);
    oval(91, 120, 67, 67, 255);
    for (int i = 0; i < 100; i++)
        box(rnd(W), rnd(196), rnd(62), .7, 226);
    birds(34, 67);
    hills(201, 1, 164);
    hills(231, -1, 116);
    box(0, 241, W, H - 241, 218);
    for (int i = 0; i < 1550; i++) {
        double x = rnd(W), y = 242 + rnd(142);
        box(x, y, 1 + rnd((y - 220) * .17), rnd(1.9), fabs(x - 77) < rnd(63) ? 255 : 54 + rnd(168));
    }
    tri(46, 355, 288, 164, 288, 356, 22);
    box(0, 354, W, 30, 22);
    for (int i = 0; i < 90; i++) {
        double x = 99 + rnd(190), y = 400 - x * .77 + rnd(94);
        stroke(x, y, x - 18, y + 21, .9, 70);
    }
    // Whitewashed tower, iron railing, gallery and lantern.
    tri(161, 244, 174, 94, 202, 94, 18);
    tri(161, 244, 202, 94, 216, 244, 18);
    for (int y = 99; y < 235; y++) {
        int x = 177 - (y - 99) / 12;
        if (y < 135 || y > 162)
            box(x, y, 187 - x + 6, 1, 247);
    }
    box(168, 91, 40, 7, 13);
    box(163, 82, 50, 2, 13);
    for (int i = 0; i < 9; i++)
        box(164 + 6 * i, 82, 1, 10, 12);
    box(176, 61, 24, 29, 20);
    box(179, 65, 14, 15, 255);
    box(185, 65, 2, 16, 15);
    tri(170, 62, 188, 47, 206, 62, 15);
    box(187, 34, 2, 18, 15);
    box(182, 113, 5, 11, 17);
    box(180, 180, 6, 12, 17);
    box(206, 188, 56, 36, 18);
    box(209, 189, 24, 26, 245);
    tri(202, 189, 220, 167, 240, 189, 14);
    tri(220, 167, 266, 189, 238, 189, 14);
    tri(220, 167, 249, 167, 266, 189, 14);
    box(216, 192, 7, 11, 22);
    tree(274, 201, 88, 18);
    tree(253, 201, 58, 22);
}
static void night(void) {
    box(0, 0, W, H, 29);
    for (int i = 0; i < 430; i++) {
        double x = rnd(W), y = rnd(218);
        oval(x, y, .3 + rnd(.8), .5 + rnd(.8), 135 + rnd(120));
        if (i % 29 == 0) {
            stroke(x - 3, y, x + 3, y, .8, 244);
            stroke(x, y - 5, x, y + 5, .8, 244);
        }
    }
    oval(195, 92, 46, 46, 250);
    oval(176, 76, 44, 44, 29);
    hills(193, 2.2, 148);
    hills(215, 4, 97);
    hills(240, 3, 55);
    for (int i = 0; i < 85; i++)
        tree(rnd(W), 270, 12 + rnd(52), 31);
    // Viaduct and the final lit carriages.
    box(0, 277, W, 107, 86);
    box(0, 267, W, 11, 12);
    for (int x = -30; x < 300; x += 60) {
        box(x, 277, 12, 107, 14);
        for (int j = 0; j < 25; j++) {
            int dy = 29 - sqrt(24 * 24 - j * j);
            box(x + 12 + j, 277, 1, dy, 14);
            box(x + 59 - j, 277, 1, dy, 14);
        }
    }
    for (int i = -1; i < 3; i++) {
        int x = 21 + 56 * i;
        box(x, 246, 54, 19, 11);
        box(x + 2, 244, 50, 3, 11);
        for (int j = 0; j < 6; j++)
            box(x + 5 + j * 8, 249, 5, 8, 242);
        oval(x + 8, 264, 4, 4, 11);
        oval(x + 45, 264, 4, 4, 11);
    }
    box(187, 241, 22, 24, 12);
    box(208, 249, 28, 15, 12);
    box(225, 235, 7, 17, 12);
    box(191, 246, 10, 9, 245);
    box(221, 235, 14, 4, 11);
    oval(223, 262, 7, 7, 11);
    for (int i = 0; i < 172; i++) {
        double a = rnd(1);
        oval(229 - 218 * a + rnd(11), 233 - 76 * sqrt(a) + rnd(8), 2 + a * rnd(20), 1 + a * rnd(13),
             155 + rnd(75));
    }
    for (int i = 0; i < 34; i++)
        tree(rnd(W), 391, rnd(62) + 14, 14);
    tree(24, 382, 210, 14);
    tree(266, 384, 95, 20);
}
static void balloon(void) {
    box(0, 0, W, H, 235);
    for (int i = 0; i < 135; i++)
        box(rnd(W), rnd(233), 5 + rnd(50), .9, 202);
    for (int i = 0; i < 7; i++) {
        double x = rnd(W), y = 40 + rnd(165);
        for (int j = 0; j < 15; j++)
            oval(x + rnd(85), y - rnd(9), 19, 6 + rnd(9), 255);
    }
    hills(218, 3.1, 181);
    hills(251, 4.5, 126);
    hills(291, 1.8, 72);
    for (int i = 0; i < 85; i++)
        tree(rnd(W), 384, 23 + rnd(61), 26);
    tree(260, 381, 140, 25);
    tree(39, 389, 108, 26);
    for (int k = 0; k < 2; k++) {
        CGContextSaveGState(ctx);
        CGContextTranslateCTM(ctx, k ? 205 : 111, k ? 153 : 85);
        if (k)
            CGContextScaleCTM(ctx, .38, .38);
        for (int j = 0; j < 4; j++)
            stroke(-24 + 16 * j, 75, -8 + j * 5, 103, 1.4, 21);
        box(-10, 99, 20, 15, 26);
        box(-12, 98, 24, 4, 10);
        for (int j = 0; j < 7; j++) {
            double w = 63 - 9 * j;
            oval(0, 0, w, 58, j % 2 ? 248 : 20);
            tri(-w * .84, 30, -w * .30, 80, w * .84, 30, j % 2 ? 248 : 20);
            tri(w * .84, 30, -w * .30, 80, w * .30, 80, j % 2 ? 248 : 20);
        }
        box(-20, 78, 40, 5, 20);
        CGContextRestoreGState(ctx);
    }
    birds(175, 61);
}
static int embedded(void) {
    CFMutableDataRef bytes = CFDataCreateMutable(NULL, 0);
    uint8_t buf[8192];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, stdin)))
        CFDataAppendBytes(bytes, buf, n);
    if (!CFDataGetLength(bytes)) {
        CFRelease(bytes);
        return 0;
    }
    CGImageSourceRef src = CGImageSourceCreateWithData(bytes, NULL);
    CFRelease(bytes);
    if (!src)
        return 0;
    int side = H * S;
    CFNumberRef size = CFNumberCreate(NULL, kCFNumberIntType, &side);
    const void *keys[] = {kCGImageSourceCreateThumbnailFromImageAlways,
                          kCGImageSourceCreateThumbnailWithTransform,
                          kCGImageSourceThumbnailMaxPixelSize};
    const void *vals[] = {kCFBooleanTrue, kCFBooleanTrue, size};
    CFDictionaryRef options = CFDictionaryCreate(NULL, keys, vals, 3, NULL, NULL);
    CGImageRef img = CGImageSourceCreateThumbnailAtIndex(src, 0, options);
    CFRelease(options);
    CFRelease(size);
    CFRelease(src);
    if (!img)
        return 0;
    double scale = fmin((double)W / CGImageGetWidth(img), (double)H / CGImageGetHeight(img));
    double w = CGImageGetWidth(img) * scale, h = CGImageGetHeight(img) * scale;
    box(0, 0, W, H, 236);
    CGContextSaveGState(ctx);
    CGContextTranslateCTM(ctx, 0, H);
    CGContextScaleCTM(ctx, 1, -1);
    CGContextDrawImage(ctx, CGRectMake((W - w) / 2, (H - h) / 2, w, h), img);
    CGContextRestoreGState(ctx);
    CGImageRelease(img);
    return 1;
}
int main(int argc, char **argv) {
    if (argc != 2)
        return 1;
    seed = strtoul(argv[1], NULL, 10);
    CGColorSpaceRef gray = CGColorSpaceCreateDeviceGray();
    ctx = CGBitmapContextCreate(pixels, W * S, H * S, 8, W * S, gray, kCGImageAlphaNone);
    CGColorSpaceRelease(gray);
    if (!ctx)
        return 2;
    CGContextTranslateCTM(ctx, 0, H * S);
    CGContextScaleCTM(ctx, S, -S);
    int art = !embedded();
    if (art) {
        switch (seed % 3) {
        case 0:
            lighthouse();
            break;
        case 1:
            night();
            break;
        default:
            balloon();
        }
    }
    CGContextRelease(ctx);
    for (int y = 0; y < H; y++) {
        unsigned packed = 0;
        for (int x = 0; x < W; x++) {
            int sum = 0;
            for (int j = 0; j < S; j++)
                for (int k = 0; k < S; k++)
                    sum += pixels[y * S + j][x * S + k];
            int g = sum / (S * S);
            if (art)
                g += ((int)rnd(27)) - 13;
            packed = packed * 16 + (unsigned)(fmax(0, fmin(g + 8, 255)) / 17);
            if (x % 2) {
                putchar(packed);
                packed = 0;
            }
        }
    }
    return fflush(stdout) == EOF;
}
