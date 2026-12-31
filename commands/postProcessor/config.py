from ...config import ADDIN_NAME, COMPANY_NAME

#
# Configuration for the djr_batchpost add-in.
# Global variables shared across the post-processing command.
#

SETTINGS_VERSION = 8

#palettes
POST_PROCESSOR_PALETTE_ID = f'{COMPANY_NAME}_{ADDIN_NAME}_post_processor_palette_id'

CMD_ID = f'{COMPANY_NAME}_{ADDIN_NAME}_postProcessorDialog'
CMD_NAME = 'DJR Batch Post'
CMD_DESCRIPTION = 'Batch post-process Fusion CAM operations into one or more G-code files, with optional rapid restoration, multi-setup merge, and A-axis rotation.'

# Combined post with a small dialog
QUICK_CMD_ID = f'{COMPANY_NAME}_{ADDIN_NAME}_postCombined'
QUICK_CMD_NAME = 'Post Combined'
QUICK_CMD_DESCRIPTION = ('Post the setups, folders or operations selected in the browser (or all setups) into one combined G-code file, '
                         'using the NC Program and options last used in DJR Batch Post.')

# Same action from the right-click menu of a setup, folder or operation
QUICK_CTX_CMD_ID = f'{COMPANY_NAME}_{ADDIN_NAME}_postCombinedSetup'
QUICK_CTX_CMD_NAME = 'Post Combined (DJR)'
QUICK_CTX_CMD_DESCRIPTION = 'Post the selected setups, folders or operations into one G-code file.'

# Configure dialog (post processor, output folder, defaults)
CONFIG_CMD_ID = f'{COMPANY_NAME}_{ADDIN_NAME}_configure'
CONFIG_CMD_NAME = 'Configure DJR Batch Post'
CONFIG_CMD_DESCRIPTION = ('Choose the post processor and output folder that Post Combined uses when it creates an NC Program, '
                          'and the default G-code options for new documents.')
