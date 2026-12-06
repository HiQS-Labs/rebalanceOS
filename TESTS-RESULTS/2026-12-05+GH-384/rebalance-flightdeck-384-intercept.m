#import <AppKit/AppKit.h>
#import <objc/runtime.h>

static BOOL recordURL(NSWorkspace *workspace, SEL action, NSURL *url) {
    const char *path = getenv("FLIGHTDECK_SMOKE_OPEN_LOG");
    if (!path) return NO;
    [[url.absoluteString stringByAppendingString:@"\n"] writeToFile:@(path)
        atomically:YES encoding:NSUTF8StringEncoding error:nil];
    return YES;
}

__attribute__((constructor)) static void intercept(void) {
    Method open = class_getInstanceMethod(NSWorkspace.class, @selector(openURL:));
    method_setImplementation(open, (IMP)recordURL);
}
