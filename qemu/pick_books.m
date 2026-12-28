// Standard macOS multi-selection dialog. Return paths as JSON, including on cancel.
#import <AppKit/AppKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2) return 2;
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSOpenPanel *picker = [NSOpenPanel openPanel];
        picker.title = @"Zero";
        picker.message = @"Choose up to 32 EPUBs for your library. Hold Command to select several.";
        picker.prompt = @"Open Library";
        picker.canChooseDirectories = NO;
        picker.canChooseFiles = YES;
        picker.allowsMultipleSelection = YES;
        picker.allowedContentTypes = @[[UTType typeWithFilenameExtension:@"epub"]];
        picker.directoryURL = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]] isDirectory:YES];
        [app activateIgnoringOtherApps:YES];
        NSArray *paths = [picker runModal] == NSModalResponseOK ? [picker.URLs valueForKey:@"path"] : @[];
        NSData *data = [NSJSONSerialization dataWithJSONObject:paths options:0 error:NULL];
        if (!data) return 1;
        [[NSFileHandle fileHandleWithStandardOutput] writeData:data];
    }
    return 0;
}
