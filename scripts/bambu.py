"""Where Bambu Studio is. The default is the Mac application. On another system set both variables."""
import os

BINARY = os.environ.get('BAMBU_STUDIO', '/Applications/BambuStudio.app/Contents/MacOS/BambuStudio')
RESOURCES = os.environ.get('BAMBU_RESOURCES', '/Applications/BambuStudio.app/Contents/Resources')
