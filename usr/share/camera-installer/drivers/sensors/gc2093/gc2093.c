// SPDX-License-Identifier: GPL-2.0
/*
 * A V4L2 driver for Sony gc2093 cameras.
 * Copyright (C) 2022, Raspberry Pi Ltd
 *
 * Based on gc2093 camera driver
 * Copyright (C) 2020 Raspberry Pi Ltd
 */
#include <linux/unaligned.h>
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-device.h>
#include <media/v4l2-event.h>
#include <media/v4l2-fwnode.h>
#include <media/v4l2-mediabus.h>
#include <media/media-entity.h>
#include <media/media-device.h>


/*
 * Parameter to adjust Quad Bayer re-mosaic broken line correction
 * strength, used in full-resolution mode only. Set zero to disable.
 */
static int qbc_adjust = 2;
module_param(qbc_adjust, int, 0644);
MODULE_PARM_DESC(qbc_adjust, "Quad Bayer broken line correction strength [0,2-5]");

#define gc2093_REG_VALUE_08BIT		1
#define gc2093_REG_VALUE_16BIT		2

/* Chip ID */
#define gc2093_REG_CHIP_ID		0x03f1
#define gc2093_CHIP_ID			0x2093

#define gc2093_REG_MODE_SELECT		0x0190
#define gc2093_MODE_STANDBY		0x00
#define gc2093_MODE_STREAMING		0x01

#define gc2093_REG_ORIENTATION		0x0017

#define gc2093_INCLK_FREQ		24000000

/* Default initial pixel rate, will get updated for each mode. */
#define gc2093_INITIAL_PIXEL_RATE	99000000

/* V_TIMING internal */
#define gc2093_REG_FRAME_LENGTH_H	0x0041
#define gc2093_REG_FRAME_LENGTH_L	0x0042
#define gc2093_FRAME_LENGTH_MAX		0x3fff

/* Long exposure multiplier */
#define gc2093_LONG_EXP_SHIFT_MAX	7
#define gc2093_LONG_EXP_SHIFT_REG	0x3100

/* Exposure control */
#define gc2093_REG_EXPOSURE_H     	0x0003
#define gc2093_REG_EXPOSURE_L		0x0004

#define gc2093_EXPOSURE_OFFSET		4
#define gc2093_EXPOSURE_DEFAULT		0x107c
#define gc2093_EXPOSURE_STEP		1
#define gc2093_EXPOSURE_MIN		4
#define gc2093_EXPOSURE_MAX		(gc2093_FRAME_LENGTH_MAX - gc2093_EXPOSURE_OFFSET)

/* Analog gain control */
#define gc2093_REG_ANALOG_GAIN_L		0x00b3
#define gc2093_REG_ANALOG_GAIN_H		0x00b4
#define gc2093_ANA_GAIN_MIN		64
#define gc2093_ANA_GAIN_MAX		4700
#define gc2093_ANA_GAIN_STEP		1
#define gc2093_ANA_GAIN_DEFAULT	   128

/* Digital gain control */
#define gc2093_REG_DIGITAL_GAIN		0x00b8
#define gc2093_DGTL_GAIN_MIN		0x0100
#define gc2093_DGTL_GAIN_MAX		0xffff
#define gc2093_DGTL_GAIN_DEFAULT	0x0100
#define gc2093_DGTL_GAIN_STEP		1

/* Colour balance controls */
#define gc2093_REG_COLOUR_BALANCE_RED   0x0041
#define gc2093_REG_COLOUR_BALANCE_BLUE	0x0042
#define gc2093_COLOUR_BALANCE_MIN	0x01
#define gc2093_COLOUR_BALANCE_MAX	0xffff
#define gc2093_COLOUR_BALANCE_STEP	0x01
#define gc2093_COLOUR_BALANCE_DEFAULT	0x100

/* Test Pattern Control */
#define gc2093_REG_TEST_PATTERN		0x018c
#define gc2093_TEST_PATTERN_DISABLE	0
#define gc2093_TEST_PATTERN_SOLID_COLOR	1
#define gc2093_TEST_PATTERN_COLOR_BARS	2
#define gc2093_TEST_PATTERN_GREY_COLOR	3
#define gc2093_TEST_PATTERN_PN9		4

/* Test pattern colour components */
#define gc2093_REG_TEST_PATTERN_R	0x0602
#define gc2093_REG_TEST_PATTERN_GR	0x0604
#define gc2093_REG_TEST_PATTERN_B	0x0606
#define gc2093_REG_TEST_PATTERN_GB	0x0608
#define gc2093_TEST_PATTERN_COLOUR_MIN	0
#define gc2093_TEST_PATTERN_COLOUR_MAX	0x0fff
#define gc2093_TEST_PATTERN_COLOUR_STEP	1

#define gc2093_REG_BASE_SPC_GAINS_L	0x7b10
#define gc2093_REG_BASE_SPC_GAINS_R	0x7c00

/* HDR exposure ratio (long:med == med:short) */
#define gc2093_HDR_EXPOSURE_RATIO       4
#define gc2093_REG_MID_EXPOSURE		0x0001
#define gc2093_REG_SHT_EXPOSURE		0x0002
#define gc2093_REG_MID_ANALOG_GAIN	0x00b3
#define gc2093_REG_SHT_ANALOG_GAIN	0x00b4

/* QBC Re-mosaic broken line correction registers */
#define gc2093_LPF_INTENSITY_EN		0xC428
#define gc2093_LPF_INTENSITY_ENABLED	0x00
#define gc2093_LPF_INTENSITY_DISABLED	0x01
#define gc2093_LPF_INTENSITY		0xC429

/*
 * Metadata buffer holds a variety of data, all sent with the same VC/DT (0x12).
 * It comprises two scanlines (of up to 5760 bytes each, for 4608 pixels)
 * of embedded data, one line of PDAF data, and two lines of AE-HIST data
 * (AE histograms are valid for HDR mode and empty in non-HDR modes).
 */
#define gc2093_EMBEDDED_LINE_WIDTH (5 * 5760)
#define gc2093_NUM_EMBEDDED_LINES 1

enum pad_types {
	IMAGE_PAD,
	METADATA_PAD,
	NUM_PADS
};

/* gc2093 native and active pixel array size. */
#define gc2093_NATIVE_WIDTH		1928U
#define gc2093_NATIVE_HEIGHT		1088U
#define gc2093_PIXEL_ARRAY_LEFT		1U
#define gc2093_PIXEL_ARRAY_TOP		0U
#define gc2093_PIXEL_ARRAY_WIDTH	1928U
#define gc2093_PIXEL_ARRAY_HEIGHT	1088U

struct gc2093_reg {
	u16 address;
	u8 val;
};

struct gc2093_reg_list {
	unsigned int num_of_regs;
	const struct gc2093_reg *regs;
};

/* Mode : resolution and related config&values */
struct gc2093_mode {
	/* Frame width */
	unsigned int width;

	/* Frame height */
	unsigned int height;

	/* H-timing in pixels */
	unsigned int line_length_pix;

	/* Analog crop rectangle. */
	struct v4l2_rect crop;

	/* Highest possible framerate. */
	unsigned int vblank_min;

	/* Default framerate. */
	unsigned int vblank_default;

	/* Default register values */
	struct gc2093_reg_list reg_list;

	/* Not all modes have the same pixel rate. */
	u64 pixel_rate;

	/* Not all modes have the same minimum exposure. */
	u32 exposure_lines_min;

	/* Not all modes have the same exposure lines step. */
	u32 exposure_lines_step;

	/* HDR flag, used for checking if the current mode is HDR */
	bool hdr;

	/* Quad Bayer Re-mosaic flag */
	bool remosaic;
};

/* Default PDAF pixel correction gains */
static const u8 pdaf_gains[2][9] = {
	{ 0x4c, 0x4c, 0x4c, 0x46, 0x3e, 0x38, 0x35, 0x35, 0x35 },
	{ 0x35, 0x35, 0x35, 0x38, 0x3e, 0x46, 0x4c, 0x4c, 0x4c }
};

/* Link frequency setup */
enum {
	gc2093_LINK_FREQ_450MHZ,
	gc2093_LINK_FREQ_447MHZ,
	gc2093_LINK_FREQ_453MHZ,
};

static const s64 link_freqs[] = {
	[gc2093_LINK_FREQ_450MHZ] = 660000000,
	[gc2093_LINK_FREQ_447MHZ] = 447000000,
	[gc2093_LINK_FREQ_453MHZ] = 453000000,
};

/* 450MHz is the nominal "default" link frequency */
static const struct gc2093_reg link_450Mhz_regs[] = {
	{0x030E, 0x01},
	{0x030F, 0x2c},
};

static const struct gc2093_reg link_447Mhz_regs[] = {
	{0x030E, 0x01},
	{0x030F, 0x2a},
};

static const struct gc2093_reg link_453Mhz_regs[] = {
	{0x030E, 0x01},
	{0x030F, 0x2e},
};

static const struct gc2093_reg_list link_freq_regs[] = {
	[gc2093_LINK_FREQ_450MHZ] = {
		.regs = link_450Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_450Mhz_regs)
	},
	[gc2093_LINK_FREQ_447MHZ] = {
		.regs = link_447Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_447Mhz_regs)
	},
	[gc2093_LINK_FREQ_453MHZ] = {
		.regs = link_453Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_453Mhz_regs)
	},
};

static const struct gc2093_reg mode_common_regs[] = {
	/*MIPI clk:792Mbps
	Linelength:4224
	row time:26.666us
	window height:1250 
	size:1928*1088*/
	/****system****/
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0x00},
	{0x03f2, 0x00},
	{0x03f3, 0x00},
	{0x03f4, 0x36},
	{0x03f5, 0xc0},
	{0x03f6, 0x0B},
	{0x03f7, 0x01},
	{0x03f8, 0x63},
	{0x03f9, 0x40},
	{0x03fc, 0x8e},
	/****CISCTL & ANALOG****/
	{0x0087, 0x18},
	{0x00ee, 0x30},
	{0x00d0, 0xbf},
	{0x01a0, 0x00},
	{0x01a4, 0x40},
	{0x01a5, 0x40},
	{0x01a6, 0x40},
	{0x01af, 0x09},
	{0x0001, 0x00},
	{0x0002, 0x02},
	{0x0003, 0x04},
	{0x0004, 0x02},
	{0x0005, 0x02},//0x05 -> 30 fps , 0x02 -> 60 fps
	{0x0006, 0xBC},//0x28 -> 30fps  , 0xBC -> 60 fps
	{0x0007, 0x00},
	{0x0008, 0x11},
	{0x0009, 0x00},
	{0x000a, 0x02},
	{0x000b, 0x00},
	{0x000c, 0x04},
	{0x000d, 0x04},
	{0x000e, 0x40},
	{0x000f, 0x07},
	{0x0010, 0x8c},
	{0x0013, 0x15},
	{0x0019, 0x0c},
	{0x0041, 0x04},
	{0x0042, 0x40},
	{0x0053, 0x60},
	{0x008d, 0x92},
	{0x0090, 0x00},
	{0x00c7, 0xe1},
	{0x001b, 0x73},
	{0x0028, 0x0d},
	{0x0029, 0x24},
	{0x002b, 0x04},
	{0x002e, 0x23},
	{0x0037, 0x03},
	{0x0043, 0x04},
	{0x0044, 0x28},
	{0x004a, 0x01},
	{0x004b, 0x20},
	{0x0055, 0x28},
	{0x0066, 0x3f},
	{0x0068, 0x3f},
	{0x006b, 0x44},
	{0x0077, 0x00},
	{0x0078, 0x20},
	{0x007c, 0xa1},
	{0x00ce, 0x7c},
	{0x00d3, 0xd4},
	{0x00e6, 0x50},
	/*gain*/
	{0x00b6, 0xc0},
	{0x00b0, 0x68},//0x60
	/*isp*/
	{0x0101, 0x0c},
	{0x0102, 0x89},
	{0x0104, 0x01},
	{0x010f, 0x00},
	{0x0158, 0x00},
	/*dark sun*/
	{0x0123, 0x08},
	{0x0123, 0x00},
	{0x0120, 0x01},
	{0x0121, 0x04},
	{0x0122, 0xd8},
	{0x0124, 0x03},
	{0x0125, 0xff},
	{0x001a, 0x8c},
	{0x00c6, 0xe0},
	/*blk*/
	{0x0026, 0x30},
	{0x0142, 0x00},
	{0x0149, 0x1e},
	{0x014a, 0x0f},
	{0x014b, 0x00},
	{0x0155, 0x07},
	{0x0414, 0x78},
	{0x0415, 0x78},
	{0x0416, 0x78},
	{0x0417, 0x78},
	{0x0454, 0x78},
	{0x0455, 0x78},
	{0x0456, 0x78},
	{0x0457, 0x78},
	{0x04e0, 0x18},
	/*window*/
	{0x0192, 0x00},
	{0x0194, 0x01},
	{0x0195, 0x04},
	{0x0196, 0x40},
	{0x0197, 0x07},
	{0x0198, 0x88},

	/****DVP & MIPI****/
	{0x019a, 0x06},
	{0x007b, 0x2a},
	{0x0023, 0x2d},
	{0x0201, 0x27},
	{0x0202, 0x56},
	{0x0203, 0xb6},
	{0x0212, 0x8a},
	{0x0213, 0x07},
	{0x0215, 0x10},
	{0x003e, 0x91},
	/*another setting*/
	/*{0x0190, 0x01},
	{0x0191, 0x00},
	{0x0160, 0x00},
	{0x0017, 0x11},
	{0x018c, 0x00},
	{0x00b1, 0x01},
	{0x00b2, 0x00},
	{0x00b3, 0x00},
	{0x00b4, 0x00},
	{0x00b8, 0x00},
	{0x00b9, 0x00},
	{0x0204, 0x08},
	{0x0205, 0x00},
	{0x0206, 0x00},
	{0x0211, 0x60},
	{0x0214, 0xb8},
	{0x0216, 0x29},
	{0x021b, 0x08},
	{0x021c, 0x08},
	{0x021d, 0x02},
	{0x0220, 0x80},
	{0x0221, 0x10},
	{0x0222, 0x05},
	{0x0223, 0x20},
	{0x0224, 0x02},
	{0x0225, 0x20},
	{0x0226, 0x08},
	{0x0227, 0x10},
	{0x0228, 0xa0},
	{0x0229, 0x06},
	{0x022a, 0x0a},
	{0x022b, 0x08},
	{0x0230, 0x00},
	{0x0235, 0x00},
	{0x0236, 0x00},
	{0x0237, 0x00},
	{0x0238, 0x20},
	{0x0239, 0x3d},
	{0x024a, 0x9a},
	{0x024b, 0x78},
	{0x024c, 0x01},
	{0x02aa, 0x00},
	{0x007f, 0x13},
	{0x0082, 0x00},
	{0x0083, 0x04},
	{0x0084, 0x00},
	{0x0085, 0x01},
	{0x0086, 0x02},
	{0x0088, 0x00},
	{0x0089, 0x04},
	{0x008a, 0x00},
	{0x008b, 0x10},
	{0x0027, 0x00},*/
	{0x0215, 0x14},

};

static const struct gc2093_reg mode_2x2binned_regs[] = {
	/*MIPI clk:792Mbpss
	Linelength:4224
	row time:26.666us
	window height:1250 
	size:1928*1088*/
	/****system****/
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0x00},
	{0x03f2, 0x00},
	{0x03f3, 0x00},
	{0x03f4, 0x36},
	{0x03f5, 0xc0},
	{0x03f6, 0x0B},
	{0x03f7, 0x01},
	{0x03f8, 0x63},
	{0x03f9, 0x40},
	{0x03fc, 0x8e},
	/****CISCTL & ANALOG****/
	{0x0087, 0x18},
	{0x00ee, 0x30},
	{0x00d0, 0xbf},
	{0x01a0, 0x00},
	{0x01a4, 0x40},
	{0x01a5, 0x40},
	{0x01a6, 0x40},
	{0x01af, 0x09},
	{0x0001, 0x00},
	{0x0002, 0x02},
	{0x0003, 0x04},
	{0x0004, 0x02},
	{0x0005, 0x05},
	{0x0006, 0x28},
	{0x0007, 0x00},
	{0x0008, 0x11},
	{0x0009, 0x00},
	{0x000a, 0x02},
	{0x000b, 0x00},
	{0x000c, 0x04},
	{0x000d, 0x04},
	{0x000e, 0x40},
	{0x000f, 0x07},
	{0x0010, 0x8c},
	{0x0013, 0x15},
	{0x0019, 0x0c},
	{0x0041, 0x04},
	{0x0042, 0xE2},
	{0x0053, 0x60},
	{0x008d, 0x92},
	{0x0090, 0x00},
	{0x00c7, 0xe1},
	{0x001b, 0x73},
	{0x0028, 0x0d},
	{0x0029, 0x24},
	{0x002b, 0x04},
	{0x002e, 0x23},
	{0x0037, 0x03},
	{0x0043, 0x04},
	{0x0044, 0x28},
	{0x004a, 0x01},
	{0x004b, 0x20},
	{0x0055, 0x28},
	{0x0066, 0x3f},
	{0x0068, 0x3f},
	{0x006b, 0x44},
	{0x0077, 0x00},
	{0x0078, 0x20},
	{0x007c, 0xa1},
	{0x00ce, 0x7c},
	{0x00d3, 0xd4},
	{0x00e6, 0x50},
	/*gain*/
	{0x00b6, 0xc0},
	{0x00b0, 0x68},//0x60
	/*isp*/
	{0x0101, 0x0c},
	{0x0102, 0x89},
	{0x0104, 0x01},
	{0x010f, 0x00},
	{0x0158, 0x00},
	/*dark sun*/
	{0x0123, 0x08},
	{0x0123, 0x00},
	{0x0120, 0x01},
	{0x0121, 0x04},
	{0x0122, 0xd8},
	{0x0124, 0x03},
	{0x0125, 0xff},
	{0x001a, 0x8c},
	{0x00c6, 0xe0},
	/*blk*/
	{0x0026, 0x30},
	{0x0142, 0x00},
	{0x0149, 0x1e},
	{0x014a, 0x0f},
	{0x014b, 0x00},
	{0x0155, 0x07},
	{0x0414, 0x78},
	{0x0415, 0x78},
	{0x0416, 0x78},
	{0x0417, 0x78},
	{0x0454, 0x78},
	{0x0455, 0x78},
	{0x0456, 0x78},
	{0x0457, 0x78},
	{0x04e0, 0x18},
	/*window*/
	{0x0192, 0x00},
	{0x0194, 0x01},
	{0x0195, 0x04},
	{0x0196, 0x40},
	{0x0197, 0x07},
	{0x0198, 0x88},

	/****DVP & MIPI****/
	{0x019a, 0x06},
	{0x007b, 0x2a},
	{0x0023, 0x2d},
	{0x0201, 0x27},
	{0x0202, 0x56},
	{0x0203, 0xb6},
	{0x0212, 0x8a},
	{0x0213, 0x07},
	{0x0215, 0x10},
	{0x003e, 0x91},
	
	/*another setting*/
	/*{0x0190, 0x01},
	{0x0191, 0x00},
	{0x0160, 0x00},
	{0x0017, 0x00},
	{0x018c, 0x00},
	{0x00b1, 0x01},
	{0x00b2, 0x00},
	{0x00b3, 0x00},
	{0x00b4, 0x00},
	{0x00b8, 0x00},
	{0x00b9, 0x00},
	{0x0204, 0x08},
	{0x0205, 0x00},
	{0x0206, 0x00},
	{0x0211, 0x60},
	{0x0214, 0xb8},
	{0x0216, 0x29},
	{0x021b, 0x08},
	{0x021c, 0x08},
	{0x021d, 0x02},
	{0x0220, 0x80},
	{0x0221, 0x10},
	{0x0222, 0x05},
	{0x0223, 0x20},
	{0x0224, 0x02},
	{0x0225, 0x20},
	{0x0226, 0x08},
	{0x0227, 0x10},
	{0x0228, 0xa0},
	{0x0229, 0x06},
	{0x022a, 0x0a},
	{0x022b, 0x08},
	{0x0230, 0x00},
	{0x0235, 0x00},
	{0x0236, 0x00},
	{0x0237, 0x00},
	{0x0238, 0x20},
	{0x0239, 0x3d},
	{0x024a, 0x9a},
	{0x024b, 0x78},
	{0x024c, 0x01},
	{0x02aa, 0x00},
	{0x007f, 0x13},
	{0x0082, 0x00},
	{0x0083, 0x04},
	{0x0084, 0x00},
	{0x0085, 0x01},
	{0x0086, 0x02},
	{0x0088, 0x00},
	{0x0089, 0x04},
	{0x008a, 0x00},
	{0x008b, 0x10},
	{0x0027, 0x00},*/
	{0x0215, 0x14},

};

static const struct gc2093_reg mode_2x2binned_720p_regs[] = {
	/*MIPI clk:792Mbps
	Linelength:4224
	row time:26.666us
	window height:1250 
	size:1928*1088*/
	/****system****/
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0x00},
	{0x03f2, 0x00},
	{0x03f3, 0x00},
	{0x03f4, 0x36},
	{0x03f5, 0xc0},
	{0x03f6, 0x0B},
	{0x03f7, 0x01},
	{0x03f8, 0x63},
	{0x03f9, 0x40},
	{0x03fc, 0x8e},
	/****CISCTL & ANALOG****/
	{0x0087, 0x18},
	{0x00ee, 0x30},
	{0x00d0, 0xbf},
	{0x01a0, 0x00},
	{0x01a4, 0x40},
	{0x01a5, 0x40},
	{0x01a6, 0x40},
	{0x01af, 0x09},
	{0x0001, 0x00},
	{0x0002, 0x02},
	{0x0003, 0x04},
	{0x0004, 0x02},
	{0x0005, 0x05},
	{0x0006, 0x28},
	{0x0007, 0x00},
	{0x0008, 0x11},
	{0x0009, 0x00},
	{0x000a, 0x02},
	{0x000b, 0x00},
	{0x000c, 0x04},
	{0x000d, 0x04},
	{0x000e, 0x40},
	{0x000f, 0x07},
	{0x0010, 0x8c},
	{0x0013, 0x15},
	{0x0019, 0x0c},
	{0x0041, 0x04},
	{0x0042, 0xE2},
	{0x0053, 0x60},
	{0x008d, 0x92},
	{0x0090, 0x00},
	{0x00c7, 0xe1},
	{0x001b, 0x73},
	{0x0028, 0x0d},
	{0x0029, 0x24},
	{0x002b, 0x04},
	{0x002e, 0x23},
	{0x0037, 0x03},
	{0x0043, 0x04},
	{0x0044, 0x28},
	{0x004a, 0x01},
	{0x004b, 0x20},
	{0x0055, 0x28},
	{0x0066, 0x3f},
	{0x0068, 0x3f},
	{0x006b, 0x44},
	{0x0077, 0x00},
	{0x0078, 0x20},
	{0x007c, 0xa1},
	{0x00ce, 0x7c},
	{0x00d3, 0xd4},
	{0x00e6, 0x50},
	/*gain*/
	{0x00b6, 0xc0},
	{0x00b0, 0x68},//0x60
	/*isp*/
	{0x0101, 0x0c},
	{0x0102, 0x89},
	{0x0104, 0x01},
	{0x010f, 0x00},
	{0x0158, 0x00},
	/*dark sun*/
	{0x0123, 0x08},
	{0x0123, 0x00},
	{0x0120, 0x01},
	{0x0121, 0x04},
	{0x0122, 0xd8},
	{0x0124, 0x03},
	{0x0125, 0xff},
	{0x001a, 0x8c},
	{0x00c6, 0xe0},
	/*blk*/
	{0x0026, 0x30},
	{0x0142, 0x00},
	{0x0149, 0x1e},
	{0x014a, 0x0f},
	{0x014b, 0x00},
	{0x0155, 0x07},
	{0x0414, 0x78},
	{0x0415, 0x78},
	{0x0416, 0x78},
	{0x0417, 0x78},
	{0x0454, 0x78},
	{0x0455, 0x78},
	{0x0456, 0x78},
	{0x0457, 0x78},
	{0x04e0, 0x18},
	/*window*/
	{0x0192, 0x00},
	{0x0194, 0x01},
	{0x0195, 0x04},
	{0x0196, 0x40},
	{0x0197, 0x07},
	{0x0198, 0x88},

	/****DVP & MIPI****/
	{0x019a, 0x06},
	{0x007b, 0x2a},
	{0x0023, 0x2d},
	{0x0201, 0x27},
	{0x0202, 0x56},
	{0x0203, 0xb6},
	{0x0212, 0x8a},
	{0x0213, 0x07},
	{0x0215, 0x10},
	{0x003e, 0x91},
	
		/*another setting*/
	{0x0190, 0x01},
	{0x0191, 0x00},
	{0x0160, 0x00},
	{0x0017, 0x00},
	{0x018c, 0x00},
	{0x00b1, 0x01},
	{0x00b2, 0x00},
	{0x00b3, 0x00},
	{0x00b4, 0x00},
	{0x00b8, 0x00},
	{0x00b9, 0x00},
	{0x0204, 0x08},
	{0x0205, 0x00},
	{0x0206, 0x00},
	{0x0211, 0x60},
	{0x0214, 0xb8},
	{0x0216, 0x29},
	{0x021b, 0x08},
	{0x021c, 0x08},
	{0x021d, 0x02},
	{0x0220, 0x80},
	{0x0221, 0x10},
	{0x0222, 0x05},
	{0x0223, 0x20},
	{0x0224, 0x02},
	{0x0225, 0x20},
	{0x0226, 0x08},
	{0x0227, 0x10},
	{0x0228, 0xa0},
	{0x0229, 0x06},
	{0x022a, 0x0a},
	{0x022b, 0x08},
	{0x0230, 0x00},
	{0x0235, 0x00},
	{0x0236, 0x00},
	{0x0237, 0x00},
	{0x0238, 0x20},
	{0x0239, 0x3d},
	{0x024a, 0x9a},
	{0x024b, 0x78},
	{0x024c, 0x01},
	{0x02aa, 0x00},
	{0x007f, 0x13},
	{0x0082, 0x00},
	{0x0083, 0x04},
	{0x0084, 0x00},
	{0x0085, 0x01},
	{0x0086, 0x02},
	{0x0088, 0x00},
	{0x0089, 0x04},
	{0x008a, 0x00},
	{0x008b, 0x10},
	{0x0027, 0x00},
	{0x0215, 0x05},

};

static const struct gc2093_reg mode_hdr_regs[] = {
	/*MIPI clk:792Mbps
	Linelength:4224
	row time:26.666us
	window height:1250 
	size:1928*1088*/
	/****system****/
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0x00},
	{0x03f2, 0x00},
	{0x03f3, 0x00},
	{0x03f4, 0x36},
	{0x03f5, 0xc0},
	{0x03f6, 0x0B},
	{0x03f7, 0x01},
	{0x03f8, 0x63},
	{0x03f9, 0x40},
	{0x03fc, 0x8e},
	/****CISCTL & ANALOG****/
	{0x0087, 0x18},
	{0x00ee, 0x30},
	{0x00d0, 0xbf},
	{0x01a0, 0x00},
	{0x01a4, 0x40},
	{0x01a5, 0x40},
	{0x01a6, 0x40},
	{0x01af, 0x09},
	{0x0001, 0x00},
	{0x0002, 0x02},
	{0x0003, 0x04},
	{0x0004, 0x02},
	{0x0005, 0x05},
	{0x0006, 0x28},
	{0x0007, 0x00},
	{0x0008, 0x11},
	{0x0009, 0x00},
	{0x000a, 0x02},
	{0x000b, 0x00},
	{0x000c, 0x04},
	{0x000d, 0x04},
	{0x000e, 0x40},
	{0x000f, 0x07},
	{0x0010, 0x8c},
	{0x0013, 0x15},
	{0x0019, 0x0c},
	{0x0041, 0x04},
	{0x0042, 0xE2},
	{0x0053, 0x60},
	{0x008d, 0x92},
	{0x0090, 0x00},
	{0x00c7, 0xe1},
	{0x001b, 0x73},
	{0x0028, 0x0d},
	{0x0029, 0x24},
	{0x002b, 0x04},
	{0x002e, 0x23},
	{0x0037, 0x03},
	{0x0043, 0x04},
	{0x0044, 0x28},
	{0x004a, 0x01},
	{0x004b, 0x20},
	{0x0055, 0x28},
	{0x0066, 0x3f},
	{0x0068, 0x3f},
	{0x006b, 0x44},
	{0x0077, 0x00},
	{0x0078, 0x20},
	{0x007c, 0xa1},
	{0x00ce, 0x7c},
	{0x00d3, 0xd4},
	{0x00e6, 0x50},
	/*gain*/
	{0x00b6, 0xc0},
	{0x00b0, 0x68},//0x60
	/*isp*/
	{0x0101, 0x0c},
	{0x0102, 0x89},
	{0x0104, 0x01},
	{0x010f, 0x00},
	{0x0158, 0x00},
	/*dark sun*/
	{0x0123, 0x08},
	{0x0123, 0x00},
	{0x0120, 0x01},
	{0x0121, 0x04},
	{0x0122, 0xd8},
	{0x0124, 0x03},
	{0x0125, 0xff},
	{0x001a, 0x8c},
	{0x00c6, 0xe0},
	/*blk*/
	{0x0026, 0x30},
	{0x0142, 0x00},
	{0x0149, 0x1e},
	{0x014a, 0x0f},
	{0x014b, 0x00},
	{0x0155, 0x07},
	{0x0414, 0x78},
	{0x0415, 0x78},
	{0x0416, 0x78},
	{0x0417, 0x78},
	{0x0454, 0x78},
	{0x0455, 0x78},
	{0x0456, 0x78},
	{0x0457, 0x78},
	{0x04e0, 0x18},
	/*window*/
	{0x0192, 0x00},
	{0x0193, 0x00},
	{0x0194, 0x01},
	{0x0195, 0x04},
	{0x0196, 0x40},
	{0x0197, 0x07},
	{0x0198, 0x88},

	/****DVP & MIPI****/
	{0x019a, 0x06},
	{0x007b, 0x2a},
	{0x0023, 0x2d},
	{0x0201, 0x27},
	{0x0202, 0x56},
	{0x0203, 0xb6},
	{0x0212, 0x8a},
	{0x0213, 0x07},
	{0x0215, 0x10},
	{0x003e, 0x91},
	
		/*another setting*/
	{0x0190, 0x01},
	{0x0191, 0x00},
	{0x0160, 0x00},
	{0x0017, 0x00},
	{0x018c, 0x00},
	{0x00b1, 0x01},
	{0x00b2, 0x00},
	{0x00b3, 0x00},
	{0x00b4, 0x00},
	{0x00b8, 0x00},
	{0x00b9, 0x00},
	{0x0204, 0x08},
	{0x0205, 0x00},
	{0x0206, 0x00},
	{0x0211, 0x60},
	{0x0214, 0xb8},
	{0x0216, 0x29},
	{0x021b, 0x08},
	{0x021c, 0x08},
	{0x021d, 0x02},
	{0x0220, 0x80},
	{0x0221, 0x10},
	{0x0222, 0x05},
	{0x0223, 0x20},
	{0x0224, 0x02},
	{0x0225, 0x20},
	{0x0226, 0x08},
	{0x0227, 0x10},
	{0x0228, 0xa0},
	{0x0229, 0x06},
	{0x022a, 0x0a},
	{0x022b, 0x08},
	{0x0230, 0x00},
	{0x0235, 0x00},
	{0x0236, 0x00},
	{0x0237, 0x00},
	{0x0238, 0x20},
	{0x0239, 0x3d},
	{0x024a, 0x9a},
	{0x024b, 0x78},
	{0x024c, 0x01},
	{0x02aa, 0x00},
	{0x007f, 0x13},
	{0x0082, 0x00},
	{0x0083, 0x04},
	{0x0084, 0x00},
	{0x0085, 0x01},
	{0x0086, 0x02},
	{0x0088, 0x00},
	{0x0089, 0x04},
	{0x008a, 0x00},
	{0x008b, 0x10},
	{0x0027, 0x00},
	{0x0215, 0x05},

};
/* 10-bit. */
static const struct gc2093_reg mode_4608x2592_regs[] = {
	/*MIPI clk:792Mbps
	Linelength:4224
	row time:26.666us
	window height:1250 
	size:1928*1088*/
	/****system****/
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0xf0},
	{0x03fe, 0x00},
	{0x03f2, 0x00},
	{0x03f3, 0x00},
	{0x03f4, 0x36},
	{0x03f5, 0xc0},
	{0x03f6, 0x0B},
	{0x03f7, 0x01},
	{0x03f8, 0x63},
	{0x03f9, 0x40},
	{0x03fc, 0x8e},
	/****CISCTL & ANALOG****/
	{0x0087, 0x18},
	{0x00ee, 0x30},
	{0x00d0, 0xbf},
	{0x01a0, 0x00},
	{0x01a4, 0x40},
	{0x01a5, 0x40},
	{0x01a6, 0x40},
	{0x01af, 0x09},
	{0x0001, 0x00},
	{0x0002, 0x02},
	{0x0003, 0x04},
	{0x0004, 0x02},
	{0x0005, 0x05},//{0x0005, 0x05},30fps
	{0x0006, 0x28},//{0x0006, 0x28},30fps
	{0x0007, 0x00},
	{0x0008, 0x11},
	{0x0009, 0x00},
	{0x000a, 0x02},
	{0x000b, 0x00},
	{0x000c, 0x04},
	{0x000d, 0x04},
	{0x000e, 0x40},
	{0x000f, 0x07},
	{0x0010, 0x8c},
	{0x0013, 0x15},
	{0x0019, 0x0c},
	{0x0041, 0x04},
	{0x0042, 0xE2},
	{0x0053, 0x60},
	{0x008d, 0x92},
	{0x0090, 0x00},
	{0x00c7, 0xe1},
	{0x001b, 0x73},
	{0x0028, 0x0d},
	{0x0029, 0x24},
	{0x002b, 0x04},
	{0x002e, 0x23},
	{0x0037, 0x03},
	{0x0043, 0x04},
	{0x0044, 0x28},
	{0x004a, 0x01},
	{0x004b, 0x20},
	{0x0055, 0x28},
	{0x0066, 0x3f},
	{0x0068, 0x3f},
	{0x006b, 0x44},
	{0x0077, 0x00},
	{0x0078, 0x20},
	{0x007c, 0xa1},
	{0x00ce, 0x7c},
	{0x00d3, 0xd4},
	{0x00e6, 0x50},
	/*gain*/
	{0x00b6, 0xc0},
	{0x00b0, 0x68},//0x60
	/*isp*/
	{0x0101, 0x0c},
	{0x0102, 0x89},
	{0x0104, 0x01},
	{0x010f, 0x00},
	{0x0158, 0x00},
	/*dark sun*/
	{0x0123, 0x08},
	{0x0123, 0x00},
	{0x0120, 0x01},
	{0x0121, 0x04},
	{0x0122, 0xd8},
	{0x0124, 0x03},
	{0x0125, 0xff},
	{0x001a, 0x8c},
	{0x00c6, 0xe0},
	/*blk*/
	{0x0026, 0x30},
	{0x0142, 0x00},
	{0x0149, 0x1e},
	{0x014a, 0x0f},
	{0x014b, 0x00},
	{0x0155, 0x07},
	{0x0414, 0x78},
	{0x0415, 0x78},
	{0x0416, 0x78},
	{0x0417, 0x78},
	{0x0454, 0x78},
	{0x0455, 0x78},
	{0x0456, 0x78},
	{0x0457, 0x78},
	{0x04e0, 0x18},
	/*window*/
	{0x0192, 0x00},//{0x0192, 0x01},//30fps
	{0x0193, 0x00},
	{0x0194, 0x01},
	{0x0195, 0x04},
	{0x0196, 0x40},
	{0x0197, 0x07},
	{0x0198, 0x88},

	/****DVP & MIPI****/
	{0x019a, 0x06},
	{0x007b, 0x2a},
	{0x0023, 0x2d},
	{0x0201, 0x27},
	{0x0202, 0x56},
	{0x0203, 0xb6},
	{0x0212, 0x8a},
	{0x0213, 0x07},
	{0x0215, 0x10},
	{0x003e, 0x91},
	
	/*another setting*/
	/*{0x0190, 0x01},
	{0x0191, 0x00},
	{0x0160, 0x00},
	{0x0017, 0x00},
	{0x018c, 0x00},
	{0x00b1, 0x01},
	{0x00b2, 0x00},
	{0x00b3, 0x00},
	{0x00b4, 0x00},
	{0x00b8, 0x00},
	{0x00b9, 0x00},
	{0x0204, 0x08},
	{0x0205, 0x00},
	{0x0206, 0x00},
	{0x0211, 0x60},
	{0x0214, 0xb8},
	{0x0216, 0x29},
	{0x021b, 0x08},
	{0x021c, 0x08},
	{0x021d, 0x02},
	{0x0220, 0x80},
	{0x0221, 0x10},
	{0x0222, 0x05},
	{0x0223, 0x20},
	{0x0224, 0x02},
	{0x0225, 0x20},
	{0x0226, 0x08},
	{0x0227, 0x10},
	{0x0228, 0xa0},
	{0x0229, 0x06},
	{0x022a, 0x0a},
	{0x022b, 0x08},
	{0x0230, 0x00},
	{0x0235, 0x00},
	{0x0236, 0x00},
	{0x0237, 0x00},
	{0x0238, 0x20},
	{0x0239, 0x3d},
	{0x024a, 0x9a},
	{0x024b, 0x78},
	{0x024c, 0x01},
	{0x02aa, 0x00},
	{0x007f, 0x13},
	{0x0082, 0x00},
	{0x0083, 0x04},
	{0x0084, 0x00},
	{0x0085, 0x01},
	{0x0086, 0x02},
	{0x0088, 0x00},
	{0x0089, 0x04},
	{0x008a, 0x00},
	{0x008b, 0x10},
	{0x0027, 0x00},*/
	{0x0215, 0x14},

};


/* Mode configs. Keep separate lists for when HDR is enabled or not. */
static const struct gc2093_mode supported_modes_10bit_no_hdr[] = {
	{
		/* Full resolution. */
		.width = 1928,
		.height = 1088,
		.line_length_pix = 0x578,
		.crop = {
			.left = gc2093_PIXEL_ARRAY_LEFT,
			.top = gc2093_PIXEL_ARRAY_TOP,
			.width = 1928,
			.height = 1088,
		},
		.vblank_min = 20,
		.vblank_default = 20,
		.reg_list = {
			.num_of_regs = ARRAY_SIZE(mode_common_regs),
			.regs = mode_common_regs,
		},
		.pixel_rate = 99000000,
		.exposure_lines_min = 15,//15
		.exposure_lines_step = 1,
		.hdr = false,
		.remosaic = false
	},
	//{
		/* regular 2x2 binned. */
		/*.width = 1928,
		.height = 1088,
		.line_length_pix = 0x1e90,
		.crop = {
			.left = gc2093_PIXEL_ARRAY_LEFT,
			.top = gc2093_PIXEL_ARRAY_TOP,
			.width = 3856,
			.height = 2172,
		},
		.vblank_min = 40,
		.vblank_default = 1198,
		.reg_list = {
			.num_of_regs = ARRAY_SIZE(mode_2x2binned_regs),
			.regs = mode_2x2binned_regs,
		},
		.pixel_rate = 585600000,
		.exposure_lines_min = 4,
		.exposure_lines_step = 2,
		.hdr = false,
		.remosaic = false
	},*/
	
};

static const struct gc2093_mode supported_modes_10bit_hdr[] = {
	{
		/* There's only one HDR mode, which is 2x2 downscaled */
		.width = 1920,
		.height = 1080,
		.line_length_pix = 0xA50,
		.crop = {
			.left = gc2093_PIXEL_ARRAY_LEFT,
			.top = gc2093_PIXEL_ARRAY_TOP,
			.width = 1920,
			.height = 1080,
		},
		.vblank_min = 3673,
		.vblank_default = 3673,
		.reg_list = {
			.num_of_regs = ARRAY_SIZE(mode_hdr_regs),
			.regs = mode_hdr_regs,
		},
		.pixel_rate = 792000000,
		.exposure_lines_min = 8 * gc2093_HDR_EXPOSURE_RATIO * gc2093_HDR_EXPOSURE_RATIO,
		.exposure_lines_step = 2 * gc2093_HDR_EXPOSURE_RATIO * gc2093_HDR_EXPOSURE_RATIO,
		.hdr = true,
		.remosaic = false
	}
};

/*
 * The supported formats.
 * This table MUST contain 4 entries per format, to cover the various flip
 * combinations in the order
 * - no flip
 * - h flip
 * - v flip
 * - h&v flips
 */
static const u32 codes[] = {
	/* 10-bit modes. */
	MEDIA_BUS_FMT_SRGGB10_1X10,
	MEDIA_BUS_FMT_SGRBG10_1X10,
	MEDIA_BUS_FMT_SGBRG10_1X10,
	MEDIA_BUS_FMT_SBGGR10_1X10,
};

static const char * const gc2093_test_pattern_menu[] = {
	"Disabled",
	"Color Bars",
	"Solid Color",
	"Grey Color Bars",
	"PN9"
};

static const int gc2093_test_pattern_val[] = {
	gc2093_TEST_PATTERN_DISABLE,
	gc2093_TEST_PATTERN_COLOR_BARS,
	gc2093_TEST_PATTERN_SOLID_COLOR,
	gc2093_TEST_PATTERN_GREY_COLOR,
	gc2093_TEST_PATTERN_PN9,
};

/* regulator supplies */
static const char * const gc2093_supply_name[] = {
	/* Supplies can be enabled in any order */
	"vana1",  /* Analog1 (2.8V) supply */
	"vana2",  /* Analog2 (1.8V) supply */
	"vdig",  /* Digital Core (1.1V) supply */
	"vddl",  /* IF (1.8V) supply */
};

/*
 * Initialisation delay between XCLR low->high and the moment when the sensor
 * can start capture (i.e. can leave software standby), given by T7 in the
 * datasheet is 8ms.  This does include I2C setup time as well.
 *
 * Note, that delay between XCLR low->high and reading the CCI ID register (T6
 * in the datasheet) is much smaller - 600us.
 */
#define gc2093_XCLR_MIN_DELAY_US	8000
#define gc2093_XCLR_DELAY_RANGE_US	1000

struct gc2093 {
	struct device *dev;
	struct v4l2_subdev sd;
	struct media_pad pad[NUM_PADS];
	struct media_entity *csi2;
	struct media_entity *pisp_fe;
	struct media_entity *rp1_cfe_csi2_ch0;
	struct v4l2_mbus_framefmt fmt;

	struct clk *inclk;
	u32 inclk_freq;

	struct gpio_desc *reset_gpio;
	struct regulator_bulk_data supplies[ARRAY_SIZE(gc2093_supply_name)];

	struct v4l2_ctrl_handler ctrl_handler;
	/* V4L2 Controls */
	struct v4l2_ctrl *pixel_rate;
	struct v4l2_ctrl *exposure;
	struct v4l2_ctrl *vblank;
	struct v4l2_ctrl *hblank;
	struct v4l2_ctrl *hdr_mode;
	struct v4l2_ctrl *link_freq;
	struct {
		struct v4l2_ctrl *hflip;
		struct v4l2_ctrl *vflip;
	};

	/* Current mode */
	const struct gc2093_mode *mode;

	/*
	 * Mutex for serialized access:
	 * Protect sensor module set pad format and start/stop streaming safely.
	 */
	struct mutex mutex;

	/* Streaming on/off */
	bool streaming;

	/* Rewrite common registers on stream on? */
	bool common_regs_written;

	/* Current long exposure factor in use. Set through V4L2_CID_VBLANK */
	unsigned int long_exp_shift;

	unsigned int link_freq_idx;
};

static inline struct gc2093 *to_gc2093(struct v4l2_subdev *_sd)
{
	return container_of(_sd, struct gc2093, sd);
}

static inline void get_mode_table(unsigned int code,
				  const struct gc2093_mode **mode_list,
				  unsigned int *num_modes,
				  bool hdr_enable)
{
	switch (code) {
	/* 10-bit */
	case MEDIA_BUS_FMT_SRGGB10_1X10:
	case MEDIA_BUS_FMT_SGRBG10_1X10:
	case MEDIA_BUS_FMT_SGBRG10_1X10:
	case MEDIA_BUS_FMT_SBGGR10_1X10:
		if (hdr_enable) {
			printk("hdr_enable");
			*mode_list = supported_modes_10bit_hdr;
			*num_modes = ARRAY_SIZE(supported_modes_10bit_hdr);
		} else {
			printk("hdr_no_enable");
			*mode_list = supported_modes_10bit_no_hdr;
			*num_modes = ARRAY_SIZE(supported_modes_10bit_no_hdr);
		}
		break;
	default:
		*mode_list = NULL;
		*num_modes = 0;
	}
}

/* Read registers up to 2 at a time */
static int gc2093_read_reg(struct gc2093 *gc2093, u16 reg, u32 len, u32 *val)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	struct i2c_msg msgs[2];
	u8 addr_buf[2] = { reg >> 8, reg & 0xff };
	u8 data_buf[4] = { 0, };
	int ret;

	if (len > 4)
		return -EINVAL;

	/* Write register address */
	msgs[0].addr = client->addr;
	msgs[0].flags = 0;
	msgs[0].len = ARRAY_SIZE(addr_buf);
	msgs[0].buf = addr_buf;

	/* Read data from register */
	msgs[1].addr = client->addr;
	msgs[1].flags = I2C_M_RD;
	msgs[1].len = len;
	msgs[1].buf = &data_buf[4 - len];

	ret = i2c_transfer(client->adapter, msgs, ARRAY_SIZE(msgs));
	if (ret != ARRAY_SIZE(msgs))
		return -EIO;

	*val = get_unaligned_be32(data_buf);

	return 0;
}

/* Write registers up to 2 at a time */
static int gc2093_write_reg(struct gc2093 *gc2093, u16 reg, u32 len, u32 val)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	u8 buf[6];

	if (len > 4)
		return -EINVAL;

	put_unaligned_be16(reg, buf);
	put_unaligned_be32(val << (8 * (4 - len)), buf + 2);
	if (i2c_master_send(client, buf, len + 2) != len + 2)
		return -EIO;

	return 0;
}

/* Write a list of registers */
static int gc2093_write_regs(struct gc2093 *gc2093,
			     const struct gc2093_reg *regs, u32 len)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	unsigned int i;

	for (i = 0; i < len; i++) {
		int ret;
		ret = gc2093_write_reg(gc2093, regs[i].address, 1, regs[i].val);
		if (ret) {
			dev_err_ratelimited(&client->dev,
					    "Failed to write reg 0x%4.4x. error = %d\n",
					    regs[i].address, ret);

			return ret;
		}
	}

	return 0;
}

/* Get bayer order based on flip setting. */
static u32 gc2093_get_format_code(struct gc2093 *gc2093)
{
	unsigned int i;

	lockdep_assert_held(&gc2093->mutex);

	i = (gc2093->vflip->val ? 2 : 0) |
	    (gc2093->hflip->val ? 1 : 0);

	return codes[i];
}

static void gc2093_set_default_format(struct gc2093 *gc2093)
{
	struct v4l2_mbus_framefmt *fmt = &gc2093->fmt;

	/* Set default mode to max resolution */
	gc2093->mode = &supported_modes_10bit_no_hdr[0];

	/* fmt->code not set as it will always be computed based on flips */
	fmt->colorspace = V4L2_COLORSPACE_RAW;
	fmt->ycbcr_enc = V4L2_MAP_YCBCR_ENC_DEFAULT(fmt->colorspace);
	fmt->quantization = V4L2_MAP_QUANTIZATION_DEFAULT(true,
							  fmt->colorspace,
							  fmt->ycbcr_enc);
	fmt->xfer_func = V4L2_MAP_XFER_FUNC_DEFAULT(fmt->colorspace);
	fmt->width = gc2093->mode->width;
	fmt->height = gc2093->mode->height;
	fmt->field = V4L2_FIELD_NONE;
}

static int gc2093_open(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	struct gc2093 *gc2093 = to_gc2093(sd);
	struct v4l2_mbus_framefmt *try_fmt_img = v4l2_subdev_state_get_format(fh->state, IMAGE_PAD );
	struct v4l2_mbus_framefmt *try_fmt_meta = v4l2_subdev_state_get_format(fh->state, METADATA_PAD );
	struct v4l2_rect *try_crop;
	
	//enum v4l2_subdev_format_whence which = V4L2_SUBDEV_FORMAT_TRY;

	mutex_lock(&gc2093->mutex);
	
	//try_fmt_img = v4l2_subdev_state_get_stream_format(fh->state, IMAGE_PAD ,which);
	/* Initialize try_fmt for the image pad */
	if (gc2093->hdr_mode->val) {
		try_fmt_img->width = supported_modes_10bit_hdr[0].width;
		try_fmt_img->height = supported_modes_10bit_hdr[0].height;
	} else {
		try_fmt_img->width = supported_modes_10bit_no_hdr[0].width;
		try_fmt_img->height = supported_modes_10bit_no_hdr[0].height;
	}
	try_fmt_img->code = gc2093_get_format_code(gc2093);
	try_fmt_img->field = V4L2_FIELD_NONE;
	//try_fmt_meta = v4l2_subdev_state_get_stream_format(fh->state, METADATA_PAD , which);
	/* Initialize try_fmt for the embedded metadata pad */
	try_fmt_meta->width = gc2093_EMBEDDED_LINE_WIDTH;
	try_fmt_meta->height = gc2093_NUM_EMBEDDED_LINES;
	try_fmt_meta->code = MEDIA_BUS_FMT_SENSOR_DATA;
	try_fmt_meta->field = V4L2_FIELD_NONE;

	/* Initialize try_crop */
	try_crop = v4l2_subdev_state_get_crop(fh->state, IMAGE_PAD);
	try_crop->left = gc2093_PIXEL_ARRAY_LEFT;
	try_crop->top = gc2093_PIXEL_ARRAY_TOP;
	try_crop->width = gc2093_PIXEL_ARRAY_WIDTH;
	try_crop->height = gc2093_PIXEL_ARRAY_HEIGHT;

	mutex_unlock(&gc2093->mutex);

	return 0;
}

static int gc2093_set_exposure(struct gc2093 *gc2093, unsigned int val)
{
	val = max(val, gc2093->mode->exposure_lines_min);
	val -= val % gc2093->mode->exposure_lines_step;

	/*
	 * In HDR mode this will set the longest exposure. The sensor
	 * will automatically divide the medium and short ones by 4,16.
	 */
	/*return gc2093_write_reg(gc2093, gc2093_REG_EXPOSURE ,
				gc2093_REG_VALUE_16BIT,
				val >> gc2093->long_exp_shift);*/
	gc2093_write_reg(gc2093, gc2093_REG_EXPOSURE_H ,
				gc2093_REG_VALUE_08BIT,
				(val >> 8)  & 0x3F);
	gc2093_write_reg(gc2093, gc2093_REG_EXPOSURE_L ,
				gc2093_REG_VALUE_08BIT,
				val & 0xFF);
	//val >> gc2093->long_exp_shift;
	return 0;
}

static void gc2093_adjust_exposure_range(struct gc2093 *gc2093,
					 struct v4l2_ctrl *ctrl)
{
	int exposure_max, exposure_def;

	/* Honour the VBLANK limits when setting exposure. */
	exposure_max = gc2093->mode->height + gc2093->vblank->val - gc2093_EXPOSURE_OFFSET;
	exposure_def = min(exposure_max, gc2093->exposure->val);
	__v4l2_ctrl_modify_range(gc2093->exposure, gc2093->exposure->minimum,
				 exposure_max, gc2093->exposure->step,
				 exposure_def);
}
typedef struct gain_set {
	uint32_t gain_reg1;
	uint32_t gain_reg2;
	uint32_t gain_reg3;
	uint32_t gain_reg4;
	uint32_t gain_reg5;
	uint32_t gain_reg6;
	uint32_t gain_reg7;
	uint32_t total_gain;
} gain_set_t;

static gain_set_t gain_table[] = 
{     
	//0xb3	0xb8	0xb9  0x155	0xc2	0xcf	0xd9	   
	{0x00,	0x01,	0x00,	0x08,	0x10,	0x08,	0x0a,  64},//1000
	{0x10,	0x01,	0x0c,	0x08,	0x10,	0x08,	0x0a,  76},//1188
	{0x20,	0x01,	0x1b,	0x08,	0x11,	0x08,	0x0c,  91},//1422
	{0x30,	0x01,	0x2c,	0x08,	0x12,	0x08,	0x0e,  107},//1672
	{0x40,	0x01,	0x3f,	0x08,	0x14,	0x08,	0x12,  125},//1954
	{0x50,	0x02,	0x16,	0x08,	0x15,	0x08,	0x14,  147},//2297
	{0x60,	0x02,	0x35,	0x08,	0x17,	0x08,	0x18,  177},//2766
	{0x70,	0x03,	0x16,	0x08,	0x18,	0x08,	0x1a,  211},//3297
	{0x80,	0x04,	0x02,	0x08,	0x1a,	0x08,	0x1e,  248},//3875
	{0x90,	0x04,	0x31,	0x08,	0x1b,	0x08,	0x20,  297},//4641
	{0xa0,	0x05,	0x32,	0x08,	0x1d,	0x08,	0x24,  356},//5563
	{0xb0,	0x06,	0x35,	0x08,	0x1e,	0x08,	0x26,  425},//6641
	{0xc0,	0x08,	0x04,	0x08,	0x20,	0x08,	0x2a,  504},//7875
	{0x5a,	0x09,	0x19,	0x08,	0x1e,	0x08,	0x2a,  599},//9360
	{0x83,	0x0b,	0x0f,	0x08,	0x1f,	0x08,	0x2a, 709},//11079
	{0x93,	0x0d,	0x12,	0x08,	0x21,	0x08,	0x2e, 836},//13063
	{0x84,	0x10,	0x00,	0x0b,	0x22,	0x08,	0x30, 978},//15282
	{0x94,	0x12,	0x3a,	0x0b,	0x24,	0x08,	0x34, 1153},//18016
	{0x5d,	0x1a,	0x02,	0x0b,	0x26,	0x08,	0x34, 1465},//22891
	{0x9b,	0x1b,	0x20,	0x0b,	0x26,	0x08,	0x34, 1651},//25797
	{0x8c,	0x20,	0x0f,	0x0b,	0x26,	0x08,	0x34, 1936},//30235
	{0x9c,	0x26,	0x07,	0x12,	0x26,	0x08,	0x34, 2292},//35813
	{0xB6,	0x36,	0x21,	0x12,	0x26,	0x08,	0x34, 3239},//50610
	{0xad,	0x37,	0x3a,	0x12,	0x26,	0x08,	0x34, 3959},//61860
	{0xbd,	0x3d,	0x02,	0x12,	0x26,	0x08,	0x34, 4686},//73219
};  
#define ARRAY_SIZE(table) (sizeof(table)/sizeof((table)[0]))
 
static int gc2093_set_analogue_gain(struct gc2093 *gc2093, unsigned int val)
{
	/*int ret;
	ret = gc2093_write_reg(gc2093, gc2093_REG_ANALOG_GAIN_H,
			       gc2093_REG_VALUE_08BIT, (val >> 8) & 0x03);
	ret = gc2093_write_reg(gc2093, gc2093_REG_ANALOG_GAIN_L,
			       gc2093_REG_VALUE_08BIT, val & 0xFF);
	return ret;*/
	int closest_index = 0;
	uint32_t current_diff = 0xFFFFFFFF;
	for(int i=0 ; i < ARRAY_SIZE(gain_table) ; i++){
		uint32_t diff = abs((int)(gain_table[i].total_gain - val));
		if(diff < current_diff){
			current_diff = diff;
			closest_index = i;
		}
	}
	if(closest_index >= 0){
		gain_set_t *g = &gain_table[closest_index];
		gc2093_write_reg(gc2093, 0xb3 ,gc2093_REG_VALUE_08BIT, g -> gain_reg1);
		gc2093_write_reg(gc2093, 0xb8 ,gc2093_REG_VALUE_08BIT, g -> gain_reg2);
		gc2093_write_reg(gc2093, 0xb9 ,gc2093_REG_VALUE_08BIT, g -> gain_reg3);
		gc2093_write_reg(gc2093, 0x155 ,gc2093_REG_VALUE_08BIT, g -> gain_reg4);
		gc2093_write_reg(gc2093, 0xc2 ,gc2093_REG_VALUE_08BIT, g -> gain_reg5);
		gc2093_write_reg(gc2093, 0xcf ,gc2093_REG_VALUE_08BIT, g -> gain_reg6);
		gc2093_write_reg(gc2093, 0xd9 ,gc2093_REG_VALUE_08BIT, g -> gain_reg7);	
		return 0;
	}
	return -1;
}

static int gc2093_set_frame_length(struct gc2093 *gc2093, unsigned int val)
{
	int ret;

	/*gc2093->long_exp_shift = 0;

	while (val > gc2093_FRAME_LENGTH_MAX) {
		gc2093->long_exp_shift++;
		val >>= 1;
	}*/
	gc2093_write_reg(gc2093, gc2093_REG_FRAME_LENGTH_H,
			       gc2093_REG_VALUE_08BIT, (val >> 8) & 0x3F);
	gc2093_write_reg(gc2093, gc2093_REG_FRAME_LENGTH_L,
			       gc2093_REG_VALUE_08BIT, val  & 0xFF);
	
	return 0;
	
/*
	ret = gc2093_write_reg(gc2093, gc2093_REG_FRAME_LENGTH,
			       gc2093_REG_VALUE_16BIT, val);
	if (ret)
		return ret;*/

	//return gc2093_write_reg(gc2093, gc2093_LONG_EXP_SHIFT_REG,
	//			gc2093_REG_VALUE_08BIT, gc2093->long_exp_shift);
}

static void gc2093_set_framing_limits(struct gc2093 *gc2093)
{
	const struct gc2093_mode *mode = gc2093->mode;
	unsigned int hblank;

	__v4l2_ctrl_modify_range(gc2093->pixel_rate,
				 mode->pixel_rate, mode->pixel_rate,
				 1, mode->pixel_rate);

	/* Update limits and set FPS to default */
	__v4l2_ctrl_modify_range(gc2093->vblank, mode->vblank_min
				 ,((1 << gc2093_LONG_EXP_SHIFT_MAX) *
					gc2093_FRAME_LENGTH_MAX) - mode->height,
				 1, mode->vblank_default);

	/*
	 * ((1 << gc2093_LONG_EXP_SHIFT_MAX) *
					gc2093_FRAME_LENGTH_MAX) - mode->height
	 * Currently PPL is fixed to the mode specified value, so hblank
	 * depends on mode->width only, and is not changeable in any
	 * way other than changing the mode.
	 */
	hblank = mode->line_length_pix - mode->width;
	printk("V4L2_CID_HBLANK %d",hblank);

	__v4l2_ctrl_modify_range(gc2093->hblank, hblank, hblank, 1, hblank);
}

static int gc2093_set_ctrl(struct v4l2_ctrl *ctrl)
{
	struct gc2093 *gc2093 =
		container_of(ctrl->handler, struct gc2093, ctrl_handler);
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	const struct gc2093_mode *mode_list;
	unsigned int code, num_modes;
	int ret = 0;
	printk("%x",ctrl->id);

	switch (ctrl->id) {
	case V4L2_CID_VBLANK:
		/*
		 * The VBLANK control may change the limits of usable exposure,
		 * so check and adjust if necessary.
		 */
		gc2093_adjust_exposure_range(gc2093, ctrl);
		printk("V4L2_CID_VBLANK %x",ctrl->id);
		break;

	case V4L2_CID_WIDE_DYNAMIC_RANGE:
		/*
		 * The WIDE_DYNAMIC_RANGE control can also be applied immediately
		 * as it doesn't set any registers. Don't do anything if the mode
		 * already matches.
		 */
		if (gc2093->mode && gc2093->mode->hdr != ctrl->val) {
			code = gc2093_get_format_code(gc2093);
			get_mode_table(code, &mode_list, &num_modes, ctrl->val);
			gc2093->mode = v4l2_find_nearest_size(mode_list,
							      num_modes,
							      width, height,
							      gc2093->mode->width,
							      gc2093->mode->height);
			gc2093_set_framing_limits(gc2093);
		}
		printk("V4L2_CID_WIDE_DYNAMIC_RANGE %x",ctrl->id);

		break;
	}

	/*
	 * Applying V4L2 control value only happens
	 * when power is up for streaming
	 */
	if (pm_runtime_get_if_in_use(&client->dev) == 0){
		printk("pm_runtime_get_if_in_use %x",ctrl->id);
		return 0;
}
	switch (ctrl->id) {
	case V4L2_CID_ANALOGUE_GAIN:
		ret = gc2093_set_analogue_gain(gc2093, ctrl->val);
		printk("V4L2_CID_ANALOGUE_GAIN %d",ctrl->val);
		break;
	case V4L2_CID_EXPOSURE:
		ret = gc2093_set_exposure(gc2093, ctrl->val);
		printk("V4L2_CID_EXPOSURE %d",ctrl->val);

		break;
	case V4L2_CID_DIGITAL_GAIN:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_DIGITAL_GAIN,
				       gc2093_REG_VALUE_16BIT, ctrl->val);*/
		ret = 0;
		printk("V4L2_CID_DIGITAL_GAIN %d",ctrl->val);
		break;
	case V4L2_CID_TEST_PATTERN:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_TEST_PATTERN,
				       gc2093_REG_VALUE_16BIT,
				       gc2093_test_pattern_val[ctrl->val]);*/
		ret = 0;
		printk("V4L2_CID_TEST_PATTERN %d",ctrl->val);
		break;
	case V4L2_CID_TEST_PATTERN_RED:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_TEST_PATTERN_R,
				       gc2093_REG_VALUE_16BIT, ctrl->val);*/
		ret = 0;
		printk("V4L2_CID_TEST_PATTERN_RED %d",ctrl->val);
		break;
	case V4L2_CID_TEST_PATTERN_GREENR:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_TEST_PATTERN_GR,
				       gc2093_REG_VALUE_16BIT, ctrl->val);*/
		ret = 0;
		printk("V4L2_CID_TEST_PATTERN_GREENR %d",ctrl->val);
		break;
	case V4L2_CID_TEST_PATTERN_BLUE:
		/*et = gc2093_write_reg(gc2093, gc2093_REG_TEST_PATTERN_B,
				       gc2093_REG_VALUE_16BIT, ctrl->val);*/
		ret = 0;
		printk("V4L2_CID_TEST_PATTERN_BLUE %d",ctrl->val);
		break;
	case V4L2_CID_TEST_PATTERN_GREENB:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_TEST_PATTERN_GB,
				       gc2093_REG_VALUE_16BIT, ctrl->val);*/
		ret = 0;
		printk("V4L2_CID_TEST_PATTERN_GREENB %d",ctrl->val);
		break;
	case V4L2_CID_HFLIP:
		printk("V4L2_CID_HFLIP %d",ctrl->val);
	case V4L2_CID_VFLIP:
		ret = gc2093_write_reg(gc2093, gc2093_REG_ORIENTATION, 1,
				       gc2093->hflip->val |
				       gc2093->vflip->val << 1);
		printk("V4L2_CID_VFLIP %d",ctrl->val);
		break;
	case V4L2_CID_VBLANK:
		ret = gc2093_set_frame_length(gc2093,
					      gc2093->mode->height + ctrl->val);
		printk("V4L2_CID_VBLANK %d",ctrl->val);
		break;
	case V4L2_CID_NOTIFY_GAINS:
		/*ret = gc2093_write_reg(gc2093, gc2093_REG_COLOUR_BALANCE_BLUE,
				       gc2093_REG_VALUE_16BIT,
				       ctrl->p_new.p_u32[0]);
		printk("V4L2_CID_NOTIFY_GAINS1");
		if (ret)
			break;
		ret = gc2093_write_reg(gc2093, gc2093_REG_COLOUR_BALANCE_RED,
				       gc2093_REG_VALUE_16BIT,
				       ctrl->p_new.p_u32[3]);
		printk("V4L2_CID_NOTIFY_GAINS2");*/
		ret = 0;
		break;
	case V4L2_CID_WIDE_DYNAMIC_RANGE:
		/* Already handled above. */
		printk("V4L2_CID_WIDE_DYNAMIC_RANGE Already handled above %x",ctrl->id);
		break;
	default:
		dev_info(&client->dev,
			 "ctrl(id:0x%x,val:0x%x) is not handled\n",
			 ctrl->id, ctrl->val);
		//ret = -EINVAL;
		ret = 0;
		printk("default %d",ctrl->val);
		
		break;
	}

	pm_runtime_put(&client->dev);

	return ret;
}

static const struct v4l2_ctrl_ops gc2093_ctrl_ops = {
	.s_ctrl = gc2093_set_ctrl,
};

static int gc2093_enum_mbus_code(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_mbus_code_enum *code)
{
	struct gc2093 *gc2093 = to_gc2093(sd);

	if (code->pad >= NUM_PADS){
		printk("code->pad >= NUM_PADS");
		return -EINVAL;}

	if (code->pad == IMAGE_PAD) {
		if (code->index >= (ARRAY_SIZE(codes) / 4)){
			printk("code->index >= (ARRAY_SIZE(codes) / 4)");
			printk("code->index : %d",code->index);
			return -EINVAL;
			}
		

		mutex_lock(&gc2093->mutex);
		code->code = gc2093_get_format_code(gc2093);
		mutex_unlock(&gc2093->mutex);
	} else {
		if (code->index > 0){
			printk("code->index > 0");
			return -EINVAL;}

		code->code = MEDIA_BUS_FMT_SENSOR_DATA;
	}

	return 0;
}

static int gc2093_enum_frame_size(struct v4l2_subdev *sd,
				  struct v4l2_subdev_state *sd_state,
				  struct v4l2_subdev_frame_size_enum *fse)
{
	struct gc2093 *gc2093 = to_gc2093(sd);
	u32 code;

	if (fse->pad >= NUM_PADS)
		return -EINVAL;

	if (fse->pad == IMAGE_PAD) {
		const struct gc2093_mode *mode_list;
		unsigned int num_modes;

		get_mode_table(fse->code, &mode_list, &num_modes,
			       gc2093->hdr_mode->val);

		if (fse->index >= num_modes)
			return -EINVAL;

		mutex_lock(&gc2093->mutex);
		code = gc2093_get_format_code(gc2093);
		mutex_unlock(&gc2093->mutex);

		if (fse->code != code)
			return -EINVAL;

		fse->min_width = mode_list[fse->index].width;
		fse->max_width = fse->min_width;
		fse->min_height = mode_list[fse->index].height;
		fse->max_height = fse->min_height;
	} else {
		if (fse->code != MEDIA_BUS_FMT_SENSOR_DATA || fse->index > 0)
			return -EINVAL;

		fse->min_width = gc2093_EMBEDDED_LINE_WIDTH;
		fse->max_width = fse->min_width;
		fse->min_height = gc2093_NUM_EMBEDDED_LINES;
		fse->max_height = fse->min_height;
	}

	return 0;
}

static void gc2093_reset_colorspace(struct v4l2_mbus_framefmt *fmt)
{
	fmt->colorspace = V4L2_COLORSPACE_RAW;
	fmt->ycbcr_enc = V4L2_MAP_YCBCR_ENC_DEFAULT(fmt->colorspace);
	fmt->quantization = V4L2_MAP_QUANTIZATION_DEFAULT(true,
							  fmt->colorspace,
							  fmt->ycbcr_enc);
	fmt->xfer_func = V4L2_MAP_XFER_FUNC_DEFAULT(fmt->colorspace);
}

static void gc2093_update_image_pad_format(struct gc2093 *gc2093,
					   const struct gc2093_mode *mode,
					   struct v4l2_subdev_format *fmt)
{
	fmt->format.width = mode->width;
	fmt->format.height = mode->height;
	fmt->format.field = V4L2_FIELD_NONE;
	gc2093_reset_colorspace(&fmt->format);
}

static void gc2093_update_metadata_pad_format(struct v4l2_subdev_format *fmt)
{
	fmt->format.width = gc2093_EMBEDDED_LINE_WIDTH;
	fmt->format.height = gc2093_NUM_EMBEDDED_LINES;
	fmt->format.code = MEDIA_BUS_FMT_SENSOR_DATA;
	fmt->format.field = V4L2_FIELD_NONE;
}

static int gc2093_get_pad_format(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_format *fmt)
{
	struct gc2093 *gc2093 = to_gc2093(sd);

	if (fmt->pad >= NUM_PADS)
		return -EINVAL;

	mutex_lock(&gc2093->mutex);

	if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
		struct v4l2_mbus_framefmt *try_fmt =
			v4l2_subdev_state_get_format(sd_state,
							      fmt->pad);
		/* update the code which could change due to vflip or hflip */
		try_fmt->code = fmt->pad == IMAGE_PAD ?
				gc2093_get_format_code(gc2093) :
				MEDIA_BUS_FMT_SENSOR_DATA;
		fmt->format = *try_fmt;
	} else {
		if (fmt->pad == IMAGE_PAD) {
			gc2093_update_image_pad_format(gc2093, gc2093->mode,
						       fmt);
			fmt->format.code = gc2093_get_format_code(gc2093);
		} else {
			gc2093_update_metadata_pad_format(fmt);
		}
	}

	mutex_unlock(&gc2093->mutex);
	return 0;
}

static int gc2093_set_pad_format(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_format *fmt)
{
	struct v4l2_mbus_framefmt *framefmt;
	const struct gc2093_mode *mode;
	struct gc2093 *gc2093 = to_gc2093(sd);

	if (fmt->pad >= NUM_PADS)
		return -EINVAL;

	mutex_lock(&gc2093->mutex);

	if (fmt->pad == IMAGE_PAD) {
		const struct gc2093_mode *mode_list;
		unsigned int num_modes;

		/* Bayer order varies with flips */
		fmt->format.code = gc2093_get_format_code(gc2093);

		get_mode_table(fmt->format.code, &mode_list, &num_modes,
			       gc2093->hdr_mode->val);

		mode = v4l2_find_nearest_size(mode_list,
					      num_modes,
					      width, height,
					      fmt->format.width,
					      fmt->format.height);
		gc2093_update_image_pad_format(gc2093, mode, fmt);
		if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
			framefmt = v4l2_subdev_state_get_format(sd_state,
							      fmt->pad);
			*framefmt = fmt->format;
		} else {
			gc2093->mode = mode;
			gc2093_set_framing_limits(gc2093);
		}
	} else {
		if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
			framefmt = v4l2_subdev_state_get_format(sd_state,
							      fmt->pad);
			*framefmt = fmt->format;
		} else {
			/* Only one embedded data mode is supported */
			gc2093_update_metadata_pad_format(fmt);
		}
	}

	mutex_unlock(&gc2093->mutex);

	return 0;
}

static const struct v4l2_rect *
__gc2093_get_pad_crop(struct gc2093 *gc2093, struct v4l2_subdev_state *sd_state,
		      unsigned int pad, enum v4l2_subdev_format_whence which)
{
	switch (which) {
	case V4L2_SUBDEV_FORMAT_TRY:
		return v4l2_subdev_state_get_crop(sd_state, pad);
	case V4L2_SUBDEV_FORMAT_ACTIVE:
		return &gc2093->mode->crop;
	}

	return NULL;
}


static int gc2093_get_selection(struct v4l2_subdev *sd,
				struct v4l2_subdev_state *sd_state,
				struct v4l2_subdev_selection *sel)
{
	switch (sel->target) {
	case V4L2_SEL_TGT_CROP: {
		struct gc2093 *gc2093 = to_gc2093(sd);

		mutex_lock(&gc2093->mutex);
		sel->r = *__gc2093_get_pad_crop(gc2093, sd_state, sel->pad,
						sel->which);
		mutex_unlock(&gc2093->mutex);

		return 0;
	}

	case V4L2_SEL_TGT_NATIVE_SIZE:
		sel->r.left = 0;
		sel->r.top = 0;
		sel->r.width = gc2093_NATIVE_WIDTH;
		sel->r.height = gc2093_NATIVE_HEIGHT;

		return 0;

	case V4L2_SEL_TGT_CROP_DEFAULT:
	case V4L2_SEL_TGT_CROP_BOUNDS:
		sel->r.left = gc2093_PIXEL_ARRAY_LEFT;
		sel->r.top = gc2093_PIXEL_ARRAY_TOP;
		sel->r.width = gc2093_PIXEL_ARRAY_WIDTH;
		sel->r.height = gc2093_PIXEL_ARRAY_HEIGHT;

		return 0;
	}

	return -EINVAL;
}

/* Start streaming */
static int gc2093_start_streaming(struct gc2093 *gc2093)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	const struct gc2093_reg_list *reg_list, *freq_regs;
	int i, ret;
	u32 val;
	printk("gc2093_start_streaming");

	if (!gc2093->common_regs_written) {
		printk("write begin");
		ret = gc2093_write_regs(gc2093, mode_common_regs,
					ARRAY_SIZE(mode_common_regs));
		if (ret) {
			dev_err(&client->dev, "%s failed to set common settings\n",
				__func__);
			return ret;
		}
		printk("gc2093_start_streaming1");

		/*ret = gc2093_read_reg(gc2093, gc2093_REG_BASE_SPC_GAINS_L,
				      gc2093_REG_VALUE_08BIT, &val);
		if (ret == 0 && val == 0x40) {

			for (i = 0; i < 54 && ret == 0; i++) {
				ret = gc2093_write_reg(gc2093,
						       gc2093_REG_BASE_SPC_GAINS_L + i,
						       gc2093_REG_VALUE_08BIT,
						       pdaf_gains[0][i % 9]);
			}
			for (i = 0; i < 54 && ret == 0; i++) {
				ret = gc2093_write_reg(gc2093,
						       gc2093_REG_BASE_SPC_GAINS_R + i,
						       gc2093_REG_VALUE_08BIT,
						       pdaf_gains[1][i % 9]);
			}
		}
		if (ret) {
			dev_err(&client->dev, "%s failed to set PDAF gains\n",
				__func__);
			return ret;
		}*/
	printk("gc2093_start_streaming2");

		gc2093->common_regs_written = true;
	}

	/* Apply default values of current mode */
	/*reg_list = &gc2093->mode->reg_list;
	ret = gc2093_write_regs(gc2093, reg_list->regs, reg_list->num_of_regs);
	if (ret) {
		dev_err(&client->dev, "%s failed to set mode\n", __func__);
		return ret;
	}*/
	printk("gc2093_start_streaming3");

	/* Update the link frequency registers */
	/*freq_regs = &link_freq_regs[gc2093->link_freq_idx];
	ret = gc2093_write_regs(gc2093, freq_regs->regs,
				freq_regs->num_of_regs);
	if (ret) {
		dev_err(&client->dev, "%s failed to set link frequency registers\n",
			__func__);
		return ret;
	}*/
	printk("gc2093_start_streaming4");

	/* Quad Bayer re-mosaic adjustments (for full-resolution mode only) */
	/*if (gc2093->mode->remosaic && qbc_adjust > 0) {
		gc2093_write_reg(gc2093, gc2093_LPF_INTENSITY,
				 gc2093_REG_VALUE_08BIT, qbc_adjust);
		gc2093_write_reg(gc2093,
				 gc2093_LPF_INTENSITY_EN,
				 gc2093_REG_VALUE_08BIT,
				 gc2093_LPF_INTENSITY_ENABLED);
	} else {
		gc2093_write_reg(gc2093,
				 gc2093_LPF_INTENSITY_EN,
				 gc2093_REG_VALUE_08BIT,
				 gc2093_LPF_INTENSITY_DISABLED);
	}*/
	printk("gc2093_start_streaming5");

	/* Apply customized values from user */
	ret =  __v4l2_ctrl_handler_setup(gc2093->sd.ctrl_handler);
	if (ret)
		return ret;
	printk("gc2093_start_streaming6");

	/* set stream on register */
	return gc2093_write_reg(gc2093, gc2093_REG_MODE_SELECT,
				gc2093_REG_VALUE_08BIT, gc2093_MODE_STREAMING);
}

/* Stop streaming */
static void gc2093_stop_streaming(struct gc2093 *gc2093)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	int ret;

	/* set stream off register */
	ret = gc2093_write_reg(gc2093, gc2093_REG_MODE_SELECT,
			       gc2093_REG_VALUE_08BIT, gc2093_MODE_STANDBY);
	if (ret)
		dev_err(&client->dev, "%s failed to set stream\n", __func__);
}

static int gc2093_set_stream(struct v4l2_subdev *sd, int enable)
{
	struct gc2093 *gc2093 = to_gc2093(sd);
	struct i2c_client *client = v4l2_get_subdevdata(sd);
	int ret = 0;
	printk("gc2093_set_stream");
	mutex_lock(&gc2093->mutex);
	if (gc2093->streaming == enable) {
		printk("gc2093_set_stream1.1");

		mutex_unlock(&gc2093->mutex);
		return 0;
	}
	printk("gc2093_set_stream1");

	if (enable) {
		ret = pm_runtime_get_sync(&client->dev);
		if (ret < 0) {
			pm_runtime_put_noidle(&client->dev);
			goto err_unlock;
		}
	printk("gc2093_set_stream2");

		/*
		 * Apply default & customized values
		 * and then start streaming.
		 */
		ret = gc2093_start_streaming(gc2093);
		if (ret)
			goto err_rpm_put;
	} else {
		gc2093_stop_streaming(gc2093);
		pm_runtime_put(&client->dev);
	}
	printk("gc2093_set_stream3");

	gc2093->streaming = enable;

	/* vflip/hflip and hdr mode cannot change during streaming */
	__v4l2_ctrl_grab(gc2093->vflip, enable);
	__v4l2_ctrl_grab(gc2093->hflip, enable);
	__v4l2_ctrl_grab(gc2093->hdr_mode, enable);

	mutex_unlock(&gc2093->mutex);
	printk("gc2093_set_stream4");

	return ret;

err_rpm_put:
	pm_runtime_put(&client->dev);
err_unlock:
	mutex_unlock(&gc2093->mutex);
	printk("gc2093_set_stream5");

	return ret;
}

/* Power/clock management functions */
static int gc2093_power_on(struct device *dev)
{
	//return 0;
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc2093 *gc2093 = to_gc2093(sd);
	int ret;

	ret = regulator_bulk_enable(ARRAY_SIZE(gc2093_supply_name),
				    gc2093->supplies);
	if (ret) {
		dev_err(&client->dev, "%s: failed to enable regulators\n",
			__func__);
		return ret;
	}

	ret = clk_prepare_enable(gc2093->inclk);
	if (ret) {
		dev_err(&client->dev, "%s: failed to enable clock\n",
			__func__);
		goto reg_off;
	}
	int val = gpiod_get_value(gc2093->reset_gpio);
	printk("gc2093->reset_gpio = %d",val);
	gpiod_set_value_cansleep(gc2093->reset_gpio, 1);
	val = gpiod_get_value(gc2093->reset_gpio);

	printk("gc2093->reset_gpio = %d",val);

	usleep_range(gc2093_XCLR_MIN_DELAY_US,
		     gc2093_XCLR_MIN_DELAY_US + gc2093_XCLR_DELAY_RANGE_US);
	printk("power on");
	return 0;

reg_off:
	regulator_bulk_disable(ARRAY_SIZE(gc2093_supply_name),
			       gc2093->supplies);
	return ret;
}

static int gc2093_power_off(struct device *dev)
{
	return 0;
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc2093 *gc2093 = to_gc2093(sd);

	gpiod_set_value_cansleep(gc2093->reset_gpio, 0);
	regulator_bulk_disable(ARRAY_SIZE(gc2093_supply_name),
			       gc2093->supplies);
	clk_disable_unprepare(gc2093->inclk);

	/* Force reprogramming of the common registers when powered up again. */
	gc2093->common_regs_written = false;

	return 0;
}

static int __maybe_unused gc2093_suspend(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc2093 *gc2093 = to_gc2093(sd);

	if (gc2093->streaming)
		gc2093_stop_streaming(gc2093);

	return 0;
}

static int __maybe_unused gc2093_resume(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc2093 *gc2093 = to_gc2093(sd);
	int ret;

	if (gc2093->streaming) {
		ret = gc2093_start_streaming(gc2093);
		if (ret)
			goto error;
	}

	return 0;

error:
	gc2093_stop_streaming(gc2093);
	gc2093->streaming = 0;
	return ret;
}

static int gc2093_get_regulators(struct gc2093 *gc2093)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(gc2093_supply_name); i++)
		gc2093->supplies[i].supply = gc2093_supply_name[i];

	return devm_regulator_bulk_get(&client->dev,
				       ARRAY_SIZE(gc2093_supply_name),
				       gc2093->supplies);
}

/* Verify chip ID */
static int gc2093_identify_module(struct gc2093 *gc2093)
{
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	int ret;
	u32 val,val1;

	ret = gc2093_read_reg(gc2093, gc2093_REG_CHIP_ID,
			      gc2093_REG_VALUE_08BIT, &val);
	if (ret) {
		dev_err(&client->dev, "failed to read chip id %x, with error %d\n",
			gc2093_CHIP_ID, ret);
		return ret;
	}
	ret = gc2093_read_reg(gc2093, gc2093_REG_CHIP_ID-1,
			      gc2093_REG_VALUE_08BIT, &val1);
	if (ret) {
		dev_err(&client->dev, "failed to read chip id %x, with error %d\n",
			gc2093_CHIP_ID, ret);
		return ret;
	}
	val = val | val1 << 8 ;
	if (val != gc2093_CHIP_ID) {
		dev_err(&client->dev, "chip id mismatch: %x!=%x\n",
			gc2093_CHIP_ID, val);
		return -EIO;
	}

	//ret = gc2093_read_reg(gc2093, 0x0000, gc2093_REG_VALUE_16BIT, &val);
	if (!ret) {
		dev_info(&client->dev, "camera module ID 0x%04x\n", val);
		snprintf(gc2093->sd.name, sizeof(gc2093->sd.name), "gc2093%s%s",
			 "",
			 "");
	}

	return 0;
}

static const struct v4l2_subdev_core_ops gc2093_core_ops = {
	.subscribe_event = v4l2_ctrl_subdev_subscribe_event,
	.unsubscribe_event = v4l2_event_subdev_unsubscribe,
};

static const struct v4l2_subdev_video_ops gc2093_video_ops = {
	.s_stream = gc2093_set_stream,
};

static const struct v4l2_subdev_pad_ops gc2093_pad_ops = {
	.enum_mbus_code = gc2093_enum_mbus_code,
	.get_fmt = gc2093_get_pad_format,
	.set_fmt = gc2093_set_pad_format,
	.get_selection = gc2093_get_selection,
	.enum_frame_size = gc2093_enum_frame_size,
};

static const struct v4l2_subdev_ops gc2093_subdev_ops = {
	.core = &gc2093_core_ops,
	.video = &gc2093_video_ops,
	.pad = &gc2093_pad_ops,
};

static const struct v4l2_subdev_internal_ops gc2093_internal_ops = {
	.open = gc2093_open,
};

static const struct v4l2_ctrl_config gc2093_notify_gains_ctrl = {
	.ops = &gc2093_ctrl_ops,
	.id = V4L2_CID_NOTIFY_GAINS,
	.type = V4L2_CTRL_TYPE_U32,
	.min = gc2093_COLOUR_BALANCE_MIN,
	.max = gc2093_COLOUR_BALANCE_MAX,
	.step = gc2093_COLOUR_BALANCE_STEP,
	.def = gc2093_COLOUR_BALANCE_DEFAULT,
	.dims = { 4 },
	.elem_size = sizeof(u32),
};

/* Initialize control handlers */
static int gc2093_init_controls(struct gc2093 *gc2093)
{
	struct v4l2_ctrl_handler *ctrl_hdlr;
	struct i2c_client *client = v4l2_get_subdevdata(&gc2093->sd);
	struct v4l2_fwnode_device_properties props;
	struct v4l2_ctrl *ctrl;
	unsigned int i;
	int ret;

	ctrl_hdlr = &gc2093->ctrl_handler;
	ret = v4l2_ctrl_handler_init(ctrl_hdlr, 16);
	if (ret)
		return ret;

	mutex_init(&gc2093->mutex);
	ctrl_hdlr->lock = &gc2093->mutex;

	/* By default, PIXEL_RATE is read only */
	gc2093->pixel_rate = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					       V4L2_CID_PIXEL_RATE,
					       gc2093_INITIAL_PIXEL_RATE,
					       gc2093_INITIAL_PIXEL_RATE, 1,
					       gc2093_INITIAL_PIXEL_RATE);

	ctrl = v4l2_ctrl_new_int_menu(ctrl_hdlr, &gc2093_ctrl_ops,
				      V4L2_CID_LINK_FREQ, 0, 0,
				      &link_freqs[gc2093->link_freq_idx]);
	if (ctrl)
		ctrl->flags |= V4L2_CTRL_FLAG_READ_ONLY;

	/*
	 * Create the controls here, but mode specific limits are setup
	 * in the gc2093_set_framing_limits() call below.
	 */
	gc2093->vblank = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					   V4L2_CID_VBLANK, 0, 0xffff, 1, 0);
	gc2093->hblank = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					   V4L2_CID_HBLANK, 0, 0xffff, 1, 0);

	gc2093->exposure = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					     V4L2_CID_EXPOSURE,
					     gc2093_EXPOSURE_MIN,
					     gc2093_EXPOSURE_MAX,
					     gc2093_EXPOSURE_STEP,
					     gc2093_EXPOSURE_DEFAULT);

	v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops, V4L2_CID_ANALOGUE_GAIN,
			  gc2093_ANA_GAIN_MIN, gc2093_ANA_GAIN_MAX,
			  gc2093_ANA_GAIN_STEP, gc2093_ANA_GAIN_DEFAULT);

	v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops, V4L2_CID_DIGITAL_GAIN,
			  gc2093_DGTL_GAIN_MIN, gc2093_DGTL_GAIN_MAX,
			  gc2093_DGTL_GAIN_STEP, gc2093_DGTL_GAIN_DEFAULT);

	gc2093->hflip = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					  V4L2_CID_HFLIP, 0, 1, 1, 0);

	gc2093->vflip = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					  V4L2_CID_VFLIP, 0, 1, 1, 0);
	v4l2_ctrl_cluster(2, &gc2093->hflip);

	v4l2_ctrl_new_std_menu_items(ctrl_hdlr, &gc2093_ctrl_ops,
				     V4L2_CID_TEST_PATTERN,
				     ARRAY_SIZE(gc2093_test_pattern_menu) - 1,
				     0, 0, gc2093_test_pattern_menu);
	for (i = 0; i < 4; i++) {
		/*
		 * The assumption is that
		 * V4L2_CID_TEST_PATTERN_GREENR == V4L2_CID_TEST_PATTERN_RED + 1
		 * V4L2_CID_TEST_PATTERN_BLUE   == V4L2_CID_TEST_PATTERN_RED + 2
		 * V4L2_CID_TEST_PATTERN_GREENB == V4L2_CID_TEST_PATTERN_RED + 3
		 */
		v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
				  V4L2_CID_TEST_PATTERN_RED + i,
				  gc2093_TEST_PATTERN_COLOUR_MIN,
				  gc2093_TEST_PATTERN_COLOUR_MAX,
				  gc2093_TEST_PATTERN_COLOUR_STEP,
				  gc2093_TEST_PATTERN_COLOUR_MAX);
		/* The "Solid color" pattern is white by default */
	}

	v4l2_ctrl_new_custom(ctrl_hdlr, &gc2093_notify_gains_ctrl, NULL);

	gc2093->hdr_mode = v4l2_ctrl_new_std(ctrl_hdlr, &gc2093_ctrl_ops,
					     V4L2_CID_WIDE_DYNAMIC_RANGE,
					     0, 1, 1, 0);

	ret = v4l2_fwnode_device_parse(&client->dev, &props);
	if (ret)
		goto error;

	v4l2_ctrl_new_fwnode_properties(ctrl_hdlr, &gc2093_ctrl_ops, &props);

	if (ctrl_hdlr->error) {
		ret = ctrl_hdlr->error;
		dev_err(&client->dev, "%s control init failed (%d)\n",
			__func__, ret);
		goto error;
	}

	gc2093->hblank->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;
	gc2093->hflip->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;
	gc2093->vflip->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;
	gc2093->hdr_mode->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;

	gc2093->sd.ctrl_handler = ctrl_hdlr;

	/* Setup exposure and frame/line length limits. */
	mutex_lock(&gc2093->mutex);
	gc2093_set_framing_limits(gc2093);
	mutex_unlock(&gc2093->mutex);

	return 0;

error:
	v4l2_ctrl_handler_free(ctrl_hdlr);
	mutex_destroy(&gc2093->mutex);

	return ret;
}

static void gc2093_free_controls(struct gc2093 *gc2093)
{
	v4l2_ctrl_handler_free(gc2093->sd.ctrl_handler);
	mutex_destroy(&gc2093->mutex);
}

static int gc2093_check_hwcfg(struct device *dev, struct gc2093 *gc2093)
{
	struct fwnode_handle *endpoint;
	struct v4l2_fwnode_endpoint ep_cfg = {
		.bus_type = V4L2_MBUS_CSI2_DPHY
	};
	int ret = -EINVAL;
	int i;

	endpoint = fwnode_graph_get_next_endpoint(dev_fwnode(dev), NULL);
	if (!endpoint) {
		dev_err(dev, "endpoint node not found\n");
		return -EINVAL;
	}

	if (v4l2_fwnode_endpoint_alloc_parse(endpoint, &ep_cfg)) {
		dev_err(dev, "could not parse endpoint\n");
		goto error_out;
	}

	/* Check the number of MIPI CSI2 data lanes */
	if (ep_cfg.bus.mipi_csi2.num_data_lanes != 2) {
		dev_err(dev, "only 2 data lanes are currently supported\n");
		goto error_out;
	}

	/* Check the link frequency set in device tree */
	if (!ep_cfg.nr_of_link_frequencies) {
		dev_err(dev, "link-frequency property not found in DT\n");
		goto error_out;
	}

	for (i = 0; i < ARRAY_SIZE(link_freqs); i++) {
		if (link_freqs[i] == ep_cfg.link_frequencies[0]) {
			gc2093->link_freq_idx = i;
			break;
		}
	}

	if (i == ARRAY_SIZE(link_freqs)) {
		dev_err(dev, "Link frequency not supported: %lld\n",
			ep_cfg.link_frequencies[0]);
			ret = -EINVAL;
			goto error_out;
	}

	ret = 0;

error_out:
	v4l2_fwnode_endpoint_free(&ep_cfg);
	fwnode_handle_put(endpoint);

	return ret;
}
/*static int gc2093_auto_link_media_pipes(struct gc2093 *gc2093)
{
    int ret;
	printk("gc2093_auto_link_media_pipes");

    dev_info(gc2093->dev, "Auto linking GC2093 media pipeline...\n");


    printk("gc2093[0]->csi2[0]");

    ret = media_create_pad_link(
        &gc2093->sd.entity, IMAGE_PAD,
        gc2093->csi2, 0,
        MEDIA_LNK_FL_ENABLED | MEDIA_LNK_FL_IMMUTABLE);
    if (ret) {
        dev_err(gc2093->dev, "Failed to link sensor to CSI2: %d\n", ret);
        return ret;
    }
    printk("gc2093[0]->csi2[0] finished");


    printk("csi2[4]->rp1-cfe-csi2_ch0[0]");
    ret = media_create_pad_link(
        gc2093->csi2, 4,
        gc2093->rp1_cfe_csi2_ch0, 0,
        MEDIA_LNK_FL_ENABLED | MEDIA_LNK_FL_IMMUTABLE);
    if (ret) {
        dev_err(gc2093->dev, "Failed to link CSI2 to rp1-cfe-csi2_ch0: %d\n", ret);
        return ret;
    }

    dev_info(gc2093->dev, "Media pipeline linked and enabled successfully.\n");
    return 0;
}
static struct media_entity *find_entity_by_name(struct media_device *mdev, const char *name)
{
	struct media_entity *entity;
	list_for_each_entry(entity, &mdev->entities, list) {
		if (entity->name && strcmp(entity->name, name) == 0)
			return entity;
	}
	return NULL;
}*/

static int gc2093_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct gc2093 *gc2093;
	int ret;
	gc2093 = devm_kzalloc(&client->dev, sizeof(*gc2093), GFP_KERNEL);
	if (!gc2093)
		return -ENOMEM;
	gc2093 -> dev = &client -> dev;

	v4l2_i2c_subdev_init(&gc2093->sd, client, &gc2093_subdev_ops);

	/* Check the hardware configuration in device tree */
	if (gc2093_check_hwcfg(dev, gc2093))
		return -EINVAL;

	/* Get system clock (inclk) */
	gc2093->inclk = devm_clk_get(dev, "inclk");
	if (IS_ERR(gc2093->inclk))
		return dev_err_probe(dev, PTR_ERR(gc2093->inclk),
				     "failed to get inclk\n");

	gc2093->inclk_freq = clk_get_rate(gc2093->inclk);
	if (gc2093->inclk_freq != gc2093_INCLK_FREQ)
		return dev_err_probe(dev, -EINVAL,
				     "inclk frequency not supported: %d Hz\n",
				     gc2093->inclk_freq);

	ret = gc2093_get_regulators(gc2093);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get regulators\n");

	/* Request optional enable pin */
	int val = gpiod_get_value(gc2093->reset_gpio);
	printk("gc2093->reset_gpio = %d",val);

	gc2093->reset_gpio = devm_gpiod_get_optional(dev, "reset",
						     GPIOD_OUT_HIGH);
   	val = gpiod_get_value(gc2093->reset_gpio);

	printk("gc2093->reset_gpio = %d",val);

	/*
	 * The sensor must be powered for gc2093_identify_module()
	 * to be able to read the CHIP_ID register
	 */
	ret = gc2093_power_on(dev);
	if (ret)
		return ret;

	ret = gc2093_identify_module(gc2093);
	if (ret)
		goto error_power_off;

	/* Initialize default format */
	gc2093_set_default_format(gc2093);

	/* Enable runtime PM and turn off the device */
	pm_runtime_set_active(dev);
	pm_runtime_enable(dev);
	pm_runtime_idle(dev);

	/* This needs the pm runtime to be registered. */
	ret = gc2093_init_controls(gc2093);
	if (ret)
		goto error_pm_runtime;

	/* Initialize subdev */
	gc2093->sd.internal_ops = &gc2093_internal_ops;
	gc2093->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE |
			    V4L2_SUBDEV_FL_HAS_EVENTS;
	gc2093->sd.entity.function = MEDIA_ENT_F_CAM_SENSOR;

	/* Initialize source pads */
	gc2093->pad[IMAGE_PAD].flags = MEDIA_PAD_FL_SOURCE;
	gc2093->pad[METADATA_PAD].flags = MEDIA_PAD_FL_SOURCE;

	ret = media_entity_pads_init(&gc2093->sd.entity, NUM_PADS, gc2093->pad);
	if (ret) {
		dev_err(dev, "failed to init entity pads: %d\n", ret);
		goto error_handler_free;
	}

	ret = v4l2_async_register_subdev_sensor(&gc2093->sd);
	if (ret < 0) {
		dev_err(dev, "failed to register sensor sub-device: %d\n", ret);
		goto error_media_entity;
	}
	
	ret = gc2093_write_regs(gc2093, mode_common_regs,
					ARRAY_SIZE(mode_common_regs));
	if (ret) {
		dev_err(&client->dev, "%s failed to set common settings\n",
		__func__);
		}
	printk("probe success");
	/*struct media_device *mdev = gc2093->sd.v4l2_dev->mdev;

	gc2093->csi2 = find_entity_by_name(mdev, "csi2");
	gc2093->rp1_cfe_csi2_ch0 = find_entity_by_name(mdev, "rp1-cfe-csi2_ch0");

	if (!gc2093->csi2 || !gc2093->rp1_cfe_csi2_ch0) {
		dev_err(gc2093->dev, "Failed to find required media entities\n");
		return -ENODEV;
	}
	gc2093_auto_link_media_pipes(gc2093);
	printk("gc2093_auto_link_media_pipes");*/

	/*ret = gc2093_set_stream(&gc2093->sd , 1);
	if (ret < 0) {
		dev_err(dev, "gc2093_set_stream error: %d\n", ret);
		goto error_gc2093_set_stream;
	}*/
	return 0;

error_media_entity:
	printk("error_media_entity");
	media_entity_cleanup(&gc2093->sd.entity);

error_handler_free:
	printk("error_handler_free");
	gc2093_free_controls(gc2093);

error_pm_runtime:
	printk("error_pm_runtime");
	pm_runtime_disable(&client->dev);
	pm_runtime_set_suspended(&client->dev);

error_power_off:
	printk("error_power_off");
	gc2093_power_off(&client->dev);
	
	return ret;
}

static void gc2093_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc2093 *gc2093 = to_gc2093(sd);

	v4l2_async_unregister_subdev(sd);
	media_entity_cleanup(&sd->entity);
	gc2093_free_controls(gc2093);

	pm_runtime_disable(&client->dev);
	if (!pm_runtime_status_suspended(&client->dev))
		gc2093_power_off(&client->dev);
	pm_runtime_set_suspended(&client->dev);
}

static const struct of_device_id gc2093_dt_ids[] = {
	{ .compatible = "galaxycore,gc2093" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, gc2093_dt_ids);

static const struct dev_pm_ops gc2093_pm_ops = {
	SET_SYSTEM_SLEEP_PM_OPS(gc2093_suspend, gc2093_resume)
	SET_RUNTIME_PM_OPS(gc2093_power_off, gc2093_power_on, NULL)
};

static struct i2c_driver gc2093_i2c_driver = {
	.driver = {
		.name = "gc2093",
		.of_match_table	= gc2093_dt_ids,
		.pm = &gc2093_pm_ops,
	},
	.probe = gc2093_probe,
	.remove = gc2093_remove,
};

module_i2c_driver(gc2093_i2c_driver);

MODULE_AUTHOR("David Plowman <david.plowman@raspberrypi.com>");
MODULE_DESCRIPTION("galaxycore gc2093 sensor driver");
MODULE_LICENSE("GPL v2");
