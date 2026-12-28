// Render local typefaces into a compact 4-bit atlas. No font files are shipped.
#include <ft2build.h>
#include FT_FREETYPE_H
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    FT_Library lib;
    if (FT_Init_FreeType(&lib) || argc < 3 || argc % 2 != 1) return 1;
    for (int i = 1; i < argc; i += 2) {
        FT_Face face;
        if (FT_New_Face(lib, argv[i], 0, &face) ||
            FT_Set_Pixel_Sizes(face, 0, atoi(argv[i+1]))) return 2;
        for (int n = 0; n < 256; n++) {
            int ch = n < 32 || (n >= 127 && n < 160) ? '?' : n;
            const int punctuation[] = {0x2018,0x2019,0x201c,0x201d,0x2013,0x2014,0x2026,0x2022};
            if (n >= 128 && n < 136) ch = punctuation[n - 128];
            if (FT_Load_Char(face, ch, FT_LOAD_RENDER | FT_LOAD_TARGET_LIGHT)) return 3;
            FT_GlyphSlot g = face->glyph;
            FT_Bitmap *b = &g->bitmap;
            if (b->width > 255 || b->rows > 255 || b->pixel_mode != FT_PIXEL_MODE_GRAY) return 4;
            putchar(g->advance.x >> 6);
            putchar(g->bitmap_left & 255);
            putchar(g->bitmap_top & 255);
            putchar(b->width);
            putchar(b->rows);
            int high = -1;
            for (unsigned y = 0; y < b->rows; y++) {
                for (unsigned x = 0; x < b->width; x++) {
                    int alpha = b->buffer[(int)y * b->pitch + x] >> 4;
                    if (high < 0) high = alpha;
                    else { putchar((high << 4) | alpha); high = -1; }
                }
            }
            if (high >= 0) putchar(high << 4);
        }
        FT_Done_Face(face);
    }
    FT_Done_FreeType(lib);
    return fflush(stdout) == EOF;
}
