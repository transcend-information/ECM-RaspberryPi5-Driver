// SPDX-License-Identifier: GPL-2.0
/*
 * A V4L2 driver for Sony imx675 cameras.
 * Copyright (C) 2022, Raspberry Pi Ltd
 *
 * Based on Sony imx477 camera driver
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

/*
 * Parameter to adjust Quad Bayer re-mosaic broken line correction
 * strength, used in full-resolution mode only. Set zero to disable.
 */
static int qbc_adjust = 2;
module_param(qbc_adjust, int, 0644);
MODULE_PARM_DESC(qbc_adjust, "Quad Bayer broken line correction strength [0,2-5]");

#define imx675_REG_VALUE_08BIT		1
#define imx675_REG_VALUE_16BIT		2

/* Chip ID */
#define imx675_REG_CHIP_ID		0x4D12
#define imx675_CHIP_ID			0x0576

#define imx675_REG_MODE_SELECT		0x3000
#define imx675_MODE_STANDBY		0x01
#define imx675_MODE_STREAMING		0x00

#define imx675_REG_HREVERSE		0x3020
#define imx675_REG_VREVERSE		0x3021

#define imx675_INCLK_FREQ		37125000

/* Default initial pixel rate, will get updated for each mode. */
#define imx675_INITIAL_PIXEL_RATE	74250000// default 2376M/lane

/* V_TIMING internal */
#define imx675_REG_FRAME_LENGTH		0x3028
#define imx675_FRAME_LENGTH_MAX		0xffff

/* Long exposure multiplier */
#define imx675_LONG_EXP_SHIFT_MAX	7
#define imx675_LONG_EXP_SHIFT_REG	0x3100

/* Exposure control */
#define imx675_REG_EXPOSURE_L		0x3050
#define imx675_REG_EXPOSURE_M		0x3051
#define imx675_REG_EXPOSURE_H		0x3052
#define imx675_EXPOSURE_OFFSET		4
#define imx675_EXPOSURE_DEFAULT		0x2710
#define imx675_EXPOSURE_STEP		1
#define imx675_EXPOSURE_MIN		1
#define imx675_EXPOSURE_MAX		(imx675_FRAME_LENGTH_MAX - \
					 imx675_EXPOSURE_OFFSET)

/* Analog gain control */
#define imx675_REG_GAIN_0_L		0x3070
#define imx675_REG_GAIN_0_H		0x3071
#define imx675_GAIN_DEFAULT		0x64
#define imx675_GAIN_STEP		1
#define imx675_GAIN_MIN		0
#define imx675_GAIN_MAX		240

/* Digital gain control */
/*#define imx675_REG_DIGITAL_GAIN		0x020e
#define imx675_DGTL_GAIN_MIN		0x0100
#define imx675_DGTL_GAIN_MAX		0xffff
#define imx675_DGTL_GAIN_DEFAULT	0x0100
#define imx675_DGTL_GAIN_STEP		1
*/
/* Colour balance controls */
#define imx675_REG_COLOUR_BALANCE_RED   0x0b90
#define imx675_REG_COLOUR_BALANCE_BLUE	0x0b92
#define imx675_COLOUR_BALANCE_MIN	0x01
#define imx675_COLOUR_BALANCE_MAX	0xffff
#define imx675_COLOUR_BALANCE_STEP	0x01
#define imx675_COLOUR_BALANCE_DEFAULT	0x100

/* Test Pattern Control */
#define imx675_REG_TEST_PATTERN		0x0600
#define imx675_TEST_PATTERN_DISABLE	0
#define imx675_TEST_PATTERN_SOLID_COLOR	1
#define imx675_TEST_PATTERN_COLOR_BARS	2
#define imx675_TEST_PATTERN_GREY_COLOR	3
#define imx675_TEST_PATTERN_PN9		4

/* Test pattern colour components */
#define imx675_REG_TEST_PATTERN_R	0x0602
#define imx675_REG_TEST_PATTERN_GR	0x0604
#define imx675_REG_TEST_PATTERN_B	0x0606
#define imx675_REG_TEST_PATTERN_GB	0x0608
#define imx675_TEST_PATTERN_COLOUR_MIN	0
#define imx675_TEST_PATTERN_COLOUR_MAX	0x0fff
#define imx675_TEST_PATTERN_COLOUR_STEP	1

#define imx675_REG_BASE_SPC_GAINS_L	0x7b10
#define imx675_REG_BASE_SPC_GAINS_R	0x7c00

/* HDR exposure ratio (long:med == med:short) */
#define imx675_HDR_EXPOSURE_RATIO       4
#define imx675_REG_MID_EXPOSURE		0x3116
#define imx675_REG_SHT_EXPOSURE		0x0224
#define imx675_REG_MID_ANALOG_GAIN	0x3118
#define imx675_REG_SHT_ANALOG_GAIN	0x0216

/* QBC Re-mosaic broken line correction registers */
#define imx675_LPF_INTENSITY_EN		0xC428
#define imx675_LPF_INTENSITY_ENABLED	0x00
#define imx675_LPF_INTENSITY_DISABLED	0x01
#define imx675_LPF_INTENSITY		0xC429

/*
 * Metadata buffer holds a variety of data, all sent with the same VC/DT (0x12).
 * It comprises two scanlines (of up to 3260 bytes each, for 2608 pixels)
 * 2608 pixels x 10 bits per pixel / 8 bits per byte = 3260
 * of embedded data, one line of PDAF data, and two lines of AE-HIST data
 * (AE histograms are valid for HDR mode and empty in non-HDR modes).
 */
#define imx675_EMBEDDED_LINE_WIDTH (1 * 3260)
#define imx675_NUM_EMBEDDED_LINES 1

enum pad_types {
	IMAGE_PAD,
	METADATA_PAD,
	NUM_PADS
};

/* imx675 native and active pixel array size. */
#define imx675_NATIVE_WIDTH		2608U
#define imx675_NATIVE_HEIGHT		1964U
#define imx675_PIXEL_ARRAY_LEFT		8U//horizontal margin for color process
#define imx675_PIXEL_ARRAY_TOP		12U//4 ignored + 8 margin for color process
#define imx675_PIXEL_ARRAY_WIDTH	2592U
#define imx675_PIXEL_ARRAY_HEIGHT	1944U

struct imx675_reg {
	u16 address;
	u8 val;
};

struct imx675_reg_list {
	unsigned int num_of_regs;
	const struct imx675_reg *regs;
};

/* Mode : resolution and related config&values */
struct imx675_mode {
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
	struct imx675_reg_list reg_list;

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
	imx675_LINK_FREQ_1188MHZ,
	imx675_LINK_FREQ_720MHZ,
	imx675_LINK_FREQ_594MHZ,
	imx675_LINK_FREQ_360MHZ,
	imx675_LINK_FREQ_297MHZ,
};

static const s64 link_freqs[] = {
	[imx675_LINK_FREQ_1188MHZ] = 1188000000,
	[imx675_LINK_FREQ_720MHZ] = 720000000,
	[imx675_LINK_FREQ_594MHZ] = 594000000,
	[imx675_LINK_FREQ_360MHZ] = 360000000,
	[imx675_LINK_FREQ_297MHZ] = 297000000,
	
};

/* 450MHz is the nominal "default" link frequency */
static const struct imx675_reg link_1188Mhz_regs[] = {//data rate 2376Mbps/lane
	{0x3015, 0x00},
};

static const struct imx675_reg link_720Mhz_regs[] = {//data rate 1440Mbps/lane
	{0x3015, 0x03},
};

static const struct imx675_reg link_594Mhz_regs[] = {//data rate 1188Mbps/lane
	{0x3015, 0x04},
};

static const struct imx675_reg link_360Mhz_regs[] = {//data rate 720Mbps/lane
	{0x3015, 0x06},
};

static const struct imx675_reg link_297Mhz_regs[] = {//data rate 594Mbps/lane
	{0x3015, 0x07},
};

static const struct imx675_reg_list link_freq_regs[] = {
	[imx675_LINK_FREQ_1188MHZ] = {
		.regs = link_1188Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_1188Mhz_regs)
	},
	[imx675_LINK_FREQ_720MHZ] = {
		.regs = link_720Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_720Mhz_regs)
	},
	[imx675_LINK_FREQ_594MHZ] = {
		.regs = link_594Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_594Mhz_regs)
	},
	[imx675_LINK_FREQ_360MHZ] = {
		.regs = link_360Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_360Mhz_regs)
	},
	[imx675_LINK_FREQ_297MHZ] = {
		.regs = link_297Mhz_regs,
		.num_of_regs = ARRAY_SIZE(link_297Mhz_regs)
	},
};

static const struct imx675_reg mode_common_regs[] = {
	{0x3000, 0x01}, // standby
	{0x3002, 0x01}, //Master mode stop
	{0x3014, 0x03},//27Mhz
	{0x3015, 0x00},//2376M/lane
	{0x3022, 0x00},//AD 10bits
	{0x3023, 0x00},//output 10bits
	{0x3028, 0xCA},//vd period low
	{0x3029, 0x08},//vd period high
	{0x302C, 0x26},//hd period low
	{0x302D, 0x02},//hd period high
	{0x3040, 0x01},//2lane
	{0x3050, 0x04},
	{0x30A6, 0x00},
	{0x30CE, 0x02},
	{0x3148, 0x00},
	{0x3460, 0x22},
	{0x3492, 0x08},
	{0x3B1D, 0x17},
	{0x3B44, 0x3F},
	{0x3B60, 0x03},
	{0x3C03, 0x04},
	{0x3C04, 0x04},
	{0x3C0A, 0x04},
	{0x3C0B, 0x04},
	{0x3C0C, 0x04},
	{0x3C0D, 0x04},
	{0x3C0E, 0x04},
	{0x3C0F, 0x04},
	{0x3C30, 0x73},
	{0x3C3C, 0x20},
	{0x3C7C, 0xB9},
	{0x3C7D, 0x01},
	{0x3C7E, 0xB7},
	{0x3C7F, 0x01},
	{0x3CB0, 0x00},
	{0x3CB2, 0xFF},
	{0x3CB3, 0x03},
	{0x3CB4, 0xFF},
	{0x3CB5, 0x03},
	{0x3CBA, 0xFF},
	{0x3CBB, 0x03},
	{0x3CC0, 0xFF},
	{0x3CC1, 0x03},
	{0x3CC2, 0x00},
	{0x3CC6, 0xFF},
	{0x3CC7, 0x03},
	{0x3CC8, 0xFF},
	{0x3CC9, 0x03},
	{0x3E00, 0x1E},
	{0x3E02, 0x04},
	{0x3E03, 0x00},
	{0x3E20, 0x04},
	{0x3E21, 0x00},
	{0x3E22, 0x1E},
	{0x3E24, 0xBA},
	{0x3E72, 0x85},
	{0x3E76, 0x0C},
	{0x3E77, 0x01},
	{0x3E7A, 0x85},
	{0x3E7E, 0x1F},
	{0x3E82, 0xA6},
	{0x3E86, 0x2D},
	{0x3EE2, 0x33},
	{0x3EE3, 0x03},
	{0x4490, 0x07},
	{0x4494, 0x19},
	{0x4495, 0x00},
	{0x4496, 0xBB},
	{0x4497, 0x00},
	{0x4498, 0x55},
	{0x449A, 0x50},
	{0x449C, 0x50},
	{0x449E, 0x50},
	{0x44A0, 0x3C},
	{0x44A2, 0x19},
	{0x44A4, 0x19},
	{0x44A6, 0x19},
	{0x44A8, 0x4B},
	{0x44AA, 0x4B},
	{0x44AC, 0x4B},
	{0x44AE, 0x4B},
	{0x44B0, 0x3C},
	{0x44B2, 0x19},
	{0x44B4, 0x19},
	{0x44B6, 0x19},
	{0x44B8, 0x4B},
	{0x44BA, 0x4B},
	{0x44BC, 0x4B},
	{0x44BE, 0x4B},
	{0x44C0, 0x3C},
	{0x44C2, 0x19},
	{0x44C4, 0x19},
	{0x44C6, 0x19},
	{0x44C8, 0xF0},
	{0x44CA, 0xEB},
	{0x44CC, 0xEB},
	{0x44CE, 0xE6},
	{0x44D0, 0xE6},
	{0x44D2, 0xBB},
	{0x44D4, 0xBB},
	{0x44D6, 0xBB},
	{0x44D8, 0xE6},
	{0x44DA, 0xE6},
	{0x44DC, 0xE6},
	{0x44DE, 0xE6},
	{0x44E0, 0xE6},
	{0x44E2, 0xBB},
	{0x44E4, 0xBB},
	{0x44E6, 0xBB},
	{0x44E8, 0xE6},
	{0x44EA, 0xE6},
	{0x44EC, 0xE6},
	{0x44EE, 0xE6},
	{0x44F0, 0xE6},
	{0x44F2, 0xBB},
	{0x44F4, 0xBB},
	{0x44F6, 0xBB},
	{0x4538, 0x15},
	{0x4539, 0x15},
	{0x453A, 0x15},
	{0x4544, 0x15},
	{0x4545, 0x15},
	{0x4546, 0x15},
	{0x4550, 0x11},
	{0x4551, 0x11},
	{0x4552, 0x11},
	{0x4553, 0x11},
	{0x4554, 0x11},
	{0x4555, 0x11},
	{0x4556, 0x11},
	{0x4557, 0x11},
	{0x4558, 0x11},
	{0x455C, 0x11},
	{0x455D, 0x11},
	{0x455E, 0x11},
	{0x455F, 0x11},
	{0x4560, 0x11},
	{0x4561, 0x11},
	{0x4562, 0x11},
	{0x4563, 0x11},
	{0x4564, 0x11},
	//{0xFFFE, 0x00},
	//{0xFFFD, 0x00},
	//{0xFFFC, 0x00},
	{0x3000, 0x00},  // standby cancel
	//{0xFFFF, 0x18},
	{0x3002, 0x00},  //Master mode start
};

/* 10-bit. */
static const struct imx675_reg mode_2592x1944_regs[] = {
	{0x3000, 0x01}, // standby
	{0x3002, 0x01}, //Master mode stop
	{0x3014, 0x01},//37.125Mhz
	{0x3015, 0x04},//1188M/lane
	{0x3022, 0x00},//AD 10bits
	{0x3023, 0x00},//output 10bits
	{0x3028, 0x04},//vd period low
	{0x3029, 0x08},//vd period high
	{0x302C, 0x26},//hd period low
	{0x302D, 0x02},//hd period high
	{0x3040, 0x03},//4lane
	{0x3050, 0x04},
	{0x30A6, 0x00},
	{0x30CE, 0x02},
	{0x3148, 0x00},
	{0x3460, 0x22},
	{0x347b, 0x02},
	{0x3492, 0x08},
	{0x3B1D, 0x17},
	{0x3B44, 0x3F},
	{0x3B60, 0x03},
	{0x3C03, 0x04},
	{0x3C04, 0x04},
	{0x3C0A, 0x03},
	{0x3C0B, 0x03},
	{0x3C0C, 0x03},
	{0x3C0D, 0x03},
	{0x3C0E, 0x03},
	{0x3C0F, 0x03},
	{0x3C30, 0x73},
	{0x3C3C, 0x20},
	{0x3C7C, 0xB9},
	{0x3C7D, 0x01},
	{0x3C7E, 0xB7},
	{0x3C7F, 0x01},
	{0x3CB0, 0x00},
	{0x3CB2, 0xFF},
	{0x3CB3, 0x03},
	{0x3CB4, 0xFF},
	{0x3CB5, 0x03},
	{0x3CBA, 0xFF},
	{0x3CBB, 0x03},
	{0x3CC0, 0xFF},
	{0x3CC1, 0x03},
	{0x3CC2, 0x00},
	{0x3CC6, 0xFF},
	{0x3CC7, 0x03},
	{0x3CC8, 0xFF},
	{0x3CC9, 0x03},
	{0x3E00, 0x1E},
	{0x3E02, 0x04},
	{0x3E03, 0x00},
	{0x3E20, 0x04},
	{0x3E21, 0x00},
	{0x3E22, 0x1E},
	{0x3E24, 0xBA},
	{0x3E72, 0x85},
	{0x3E76, 0x0C},
	{0x3E77, 0x01},
	{0x3E7A, 0x85},
	{0x3E7E, 0x1F},
	{0x3E82, 0xA6},
	{0x3E86, 0x2D},
	{0x3EE2, 0x33},
	{0x3EE3, 0x03},
	{0x4490, 0x07},
	{0x4494, 0x19},
	{0x4495, 0x00},
	{0x4496, 0xBB},
	{0x4497, 0x00},
	{0x4498, 0x55},
	{0x449A, 0x50},
	{0x449C, 0x50},
	{0x449E, 0x50},
	{0x44A0, 0x3C},
	{0x44A2, 0x19},
	{0x44A4, 0x19},
	{0x44A6, 0x19},
	{0x44A8, 0x4B},
	{0x44AA, 0x4B},
	{0x44AC, 0x4B},
	{0x44AE, 0x4B},
	{0x44B0, 0x3C},
	{0x44B2, 0x19},
	{0x44B4, 0x19},
	{0x44B6, 0x19},
	{0x44B8, 0x4B},
	{0x44BA, 0x4B},
	{0x44BC, 0x4B},
	{0x44BE, 0x4B},
	{0x44C0, 0x3C},
	{0x44C2, 0x19},
	{0x44C4, 0x19},
	{0x44C6, 0x19},
	{0x44C8, 0xF0},
	{0x44CA, 0xEB},
	{0x44CC, 0xEB},
	{0x44CE, 0xE6},
	{0x44D0, 0xE6},
	{0x44D2, 0xBB},
	{0x44D4, 0xBB},
	{0x44D6, 0xBB},
	{0x44D8, 0xE6},
	{0x44DA, 0xE6},
	{0x44DC, 0xE6},
	{0x44DE, 0xE6},
	{0x44E0, 0xE6},
	{0x44E2, 0xBB},
	{0x44E4, 0xBB},
	{0x44E6, 0xBB},
	{0x44E8, 0xE6},
	{0x44EA, 0xE6},
	{0x44EC, 0xE6},
	{0x44EE, 0xE6},
	{0x44F0, 0xE6},
	{0x44F2, 0xBB},
	{0x44F4, 0xBB},
	{0x44F6, 0xBB},
	{0x4538, 0x15},
	{0x4539, 0x15},
	{0x453A, 0x15},
	{0x4544, 0x15},
	{0x4545, 0x15},
	{0x4546, 0x15},
	{0x4550, 0x10},
	{0x4551, 0x10},
	{0x4552, 0x10},
	{0x4553, 0x10},
	{0x4554, 0x10},
	{0x4555, 0x10},
	{0x4556, 0x10},
	{0x4557, 0x10},
	{0x4558, 0x10},
	{0x455C, 0x10},
	{0x455D, 0x10},
	{0x455E, 0x10},
	{0x455F, 0x10},
	{0x4560, 0x10},
	{0x4561, 0x10},
	{0x4562, 0x10},
	{0x4563, 0x10},
	{0x4564, 0x10},
	{0x3050, imx675_EXPOSURE_DEFAULT & 0xFF},
	{0x3051, (imx675_EXPOSURE_DEFAULT>>8) & 0xFF},
	{0x3070, imx675_GAIN_DEFAULT & 0xFF},
	{0x3071, (imx675_GAIN_DEFAULT>>8) & 0xFF},
	//{0xFFFE, 0x00},
	//{0xFFFD, 0x00},
	//{0xFFFC, 0x00},
	//{0x3000, 0x00},  // standby cancel
	//{0xFFFF, 0x18},
	//{0x3002, 0x00},  //Master mode start
};

static const struct imx675_reg mode_2x2binned_regs[] = {
	{0x0342, 0x1E},
	{0x0343, 0x90},
	{0x0340, 0x05},
	{0x0341, 0x38},
	{0x0344, 0x00},
	{0x0345, 0x00},
	{0x0346, 0x00},
	{0x0347, 0x00},
	{0x0348, 0x11},
	{0x0349, 0xFF},
	{0x034A, 0X0A},
	{0x034B, 0x1F},
	{0x0220, 0x62},
	{0x0222, 0x01},
	{0x0900, 0x01},
	{0x0901, 0x22},
	{0x0902, 0x08},
	{0x3200, 0x41},
	{0x3201, 0x41},
	{0x32D5, 0x00},
	{0x32D6, 0x00},
	{0x32DB, 0x01},
	{0x32DF, 0x00},
	{0x350C, 0x00},
	{0x350D, 0x00},
	{0x0408, 0x00},
	{0x0409, 0x00},
	{0x040A, 0x00},
	{0x040B, 0x00},
	{0x040C, 0x09},
	{0x040D, 0x00},
	{0x040E, 0x05},
	{0x040F, 0x10},
	{0x034C, 0x09},
	{0x034D, 0x00},
	{0x034E, 0x05},
	{0x034F, 0x10},
	{0x0301, 0x05},
	{0x0303, 0x02},
	{0x0305, 0x02},
	{0x0306, 0x00},
	{0x0307, 0x7A},
	{0x030B, 0x02},
	{0x030D, 0x04},
	{0x0310, 0x01},
	{0x3CA0, 0x00},
	{0x3CA1, 0x3C},
	{0x3CA4, 0x00},
	{0x3CA5, 0x3C},
	{0x3CA6, 0x00},
	{0x3CA7, 0x00},
	{0x3CAA, 0x00},
	{0x3CAB, 0x00},
	{0x3CB8, 0x00},
	{0x3CB9, 0x1C},
	{0x3CBA, 0x00},
	{0x3CBB, 0x08},
	{0x3CBC, 0x00},
	{0x3CBD, 0x1E},
	{0x3CBE, 0x00},
	{0x3CBF, 0x0A},
	{0x0202, 0x05},
	{0x0203, 0x08},
	{0x0224, 0x01},
	{0x0225, 0xF4},
	{0x3116, 0x01},
	{0x3117, 0xF4},
	{0x0204, 0x00},
	{0x0205, 0x70},
	{0x0216, 0x00},
	{0x0217, 0x70},
	{0x0218, 0x01},
	{0x0219, 0x00},
	{0x020E, 0x01},
	{0x020F, 0x00},
	{0x3118, 0x00},
	{0x3119, 0x70},
	{0x311A, 0x01},
	{0x311B, 0x00},
	{0x341a, 0x00},
	{0x341b, 0x00},
	{0x341c, 0x00},
	{0x341d, 0x00},
	{0x341e, 0x00},
	{0x341f, 0x90},
	{0x3420, 0x00},
	{0x3421, 0x6c},
	{0x3366, 0x00},
	{0x3367, 0x00},
	{0x3368, 0x00},
	{0x3369, 0x00},
};

static const struct imx675_reg mode_2x2binned_720p_regs[] = {
	{0x0342, 0x14},
	{0x0343, 0x60},
	{0x0340, 0x04},
	{0x0341, 0xB6},
	{0x0344, 0x03},
	{0x0345, 0x00},
	{0x0346, 0x01},
	{0x0347, 0xB0},
	{0x0348, 0x0E},
	{0x0349, 0xFF},
	{0x034A, 0x08},
	{0x034B, 0x6F},
	{0x0220, 0x62},
	{0x0222, 0x01},
	{0x0900, 0x01},
	{0x0901, 0x22},
	{0x0902, 0x08},
	{0x3200, 0x41},
	{0x3201, 0x41},
	{0x32D5, 0x00},
	{0x32D6, 0x00},
	{0x32DB, 0x01},
	{0x32DF, 0x01},
	{0x350C, 0x00},
	{0x350D, 0x00},
	{0x0408, 0x00},
	{0x0409, 0x00},
	{0x040A, 0x00},
	{0x040B, 0x00},
	{0x040C, 0x06},
	{0x040D, 0x00},
	{0x040E, 0x03},
	{0x040F, 0x60},
	{0x034C, 0x06},
	{0x034D, 0x00},
	{0x034E, 0x03},
	{0x034F, 0x60},
	{0x0301, 0x05},
	{0x0303, 0x02},
	{0x0305, 0x02},
	{0x0306, 0x00},
	{0x0307, 0x76},
	{0x030B, 0x02},
	{0x030D, 0x04},
	{0x0310, 0x01},
	{0x3CA0, 0x00},
	{0x3CA1, 0x3C},
	{0x3CA4, 0x01},
	{0x3CA5, 0x5E},
	{0x3CA6, 0x00},
	{0x3CA7, 0x00},
	{0x3CAA, 0x00},
	{0x3CAB, 0x00},
	{0x3CB8, 0x00},
	{0x3CB9, 0x0C},
	{0x3CBA, 0x00},
	{0x3CBB, 0x04},
	{0x3CBC, 0x00},
	{0x3CBD, 0x1E},
	{0x3CBE, 0x00},
	{0x3CBF, 0x05},
	{0x0202, 0x04},
	{0x0203, 0x86},
	{0x0224, 0x01},
	{0x0225, 0xF4},
	{0x3116, 0x01},
	{0x3117, 0xF4},
	{0x0204, 0x00},
	{0x0205, 0x70},
	{0x0216, 0x00},
	{0x0217, 0x70},
	{0x0218, 0x01},
	{0x0219, 0x00},
	{0x020E, 0x01},
	{0x020F, 0x00},
	{0x3118, 0x00},
	{0x3119, 0x70},
	{0x311A, 0x01},
	{0x311B, 0x00},
	{0x341a, 0x00},
	{0x341b, 0x00},
	{0x341c, 0x00},
	{0x341d, 0x00},
	{0x341e, 0x00},
	{0x341f, 0x60},
	{0x3420, 0x00},
	{0x3421, 0x48},
	{0x3366, 0x00},
	{0x3367, 0x00},
	{0x3368, 0x00},
	{0x3369, 0x00},

};

static const struct imx675_reg mode_hdr_regs[] = {
	/*{0x0342, 0x14},
	{0x0343, 0x60},
	{0x0340, 0x0A},
	{0x0341, 0x5B},
	{0x0344, 0x00},
	{0x0345, 0x00},
	{0x0346, 0x00},
	{0x0347, 0x00},
	{0x0348, 0x11},
	{0x0349, 0xFF},
	{0x034A, 0X0A},
	{0x034B, 0x1F},
	{0x0220, 0x01},
	{0x301C, imx675_HDR_EXPOSURE_RATIO},
	{0x0900, 0x00},
	{0x0901, 0x11},
	{0x0902, 0x0A},
	{0x3200, 0x01},
	{0x3201, 0x01},
	{0x32D5, 0x00},
	{0x32D6, 0x00},
	{0x32DB, 0x01},
	{0x32DF, 0x00},
	{0x350C, 0x00},
	{0x350D, 0x00},
	{0x0408, 0x00},
	{0x0409, 0x00},
	{0x040A, 0x00},
	{0x040B, 0x00},
	{0x040C, 0x09},
	{0x040D, 0x00},
	{0x040E, 0x05},
	{0x040F, 0x10},
	{0x034C, 0x09},
	{0x034D, 0x00},
	{0x034E, 0x05},
	{0x034F, 0x10},
	{0x0301, 0x05},
	{0x0303, 0x02},
	{0x0305, 0x02},
	{0x0306, 0x00},
	{0x0307, 0xA2},
	{0x030B, 0x02},
	{0x030D, 0x04},
	{0x0310, 0x01},
	{0x3CA0, 0x00},
	{0x3CA1, 0x00},
	{0x3CA4, 0x00},
	{0x3CA5, 0x00},
	{0x3CA6, 0x00},
	{0x3CA7, 0x28},
	{0x3CAA, 0x00},
	{0x3CAB, 0x00},
	{0x3CB8, 0x00},
	{0x3CB9, 0x30},
	{0x3CBA, 0x00},
	{0x3CBB, 0x00},
	{0x3CBC, 0x00},
	{0x3CBD, 0x32},
	{0x3CBE, 0x00},
	{0x3CBF, 0x00},
	{0x0202, 0x0A},
	{0x0203, 0x2B},
	{0x0224, 0x0A},
	{0x0225, 0x2B},
	{0x3116, 0x0A},
	{0x3117, 0x2B},
	{0x0204, 0x00},
	{0x0205, 0x00},
	{0x0216, 0x00},
	{0x0217, 0x00},
	{0x0218, 0x01},
	{0x0219, 0x00},
	{0x020E, 0x01},
	{0x020F, 0x00},
	{0x3118, 0x00},
	{0x3119, 0x00},
	{0x311A, 0x01},
	{0x311B, 0x00},
	{0x341a, 0x00},
	{0x341b, 0x00},
	{0x341c, 0x00},
	{0x341d, 0x00},
	{0x341e, 0x00},
	{0x341f, 0x90},
	{0x3420, 0x00},
	{0x3421, 0x6c},
	{0x3360, 0x01},
	{0x3361, 0x01},
	{0x3366, 0x09},
	{0x3367, 0x00},
	{0x3368, 0x05},
	{0x3369, 0x10},*/
	//
	{0x3000, 0x01}, // standby
	{0x3002, 0x01}, //Master mode stop
	{0x3014, 0x01},//37.125Mhz
	{0x3015, 0x04},//1188M/lane
	{0x3022, 0x00},//AD 10bits
	{0x3023, 0x00},//output 10bits
	{0x3028, 0x04},//vd period low
	{0x3029, 0x08},//vd period high
	{0x302C, 0x26},//hd period low
	{0x302D, 0x02},//hd period high
	{0x3040, 0x03},//4lane
	{0x3050, 0x04},
	{0x30A6, 0x00},
	{0x30CE, 0x02},
	{0x3148, 0x00},
	{0x3460, 0x22},
	{0x347b, 0x02},
	{0x3492, 0x08},
	{0x3B1D, 0x17},
	{0x3B44, 0x3F},
	{0x3B60, 0x03},
	{0x3C03, 0x04},
	{0x3C04, 0x04},
	{0x3C0A, 0x03},
	{0x3C0B, 0x03},
	{0x3C0C, 0x03},
	{0x3C0D, 0x03},
	{0x3C0E, 0x03},
	{0x3C0F, 0x03},
	{0x3C30, 0x73},
	{0x3C3C, 0x20},
	{0x3C7C, 0xB9},
	{0x3C7D, 0x01},
	{0x3C7E, 0xB7},
	{0x3C7F, 0x01},
	{0x3CB0, 0x00},
	{0x3CB2, 0xFF},
	{0x3CB3, 0x03},
	{0x3CB4, 0xFF},
	{0x3CB5, 0x03},
	{0x3CBA, 0xFF},
	{0x3CBB, 0x03},
	{0x3CC0, 0xFF},
	{0x3CC1, 0x03},
	{0x3CC2, 0x00},
	{0x3CC6, 0xFF},
	{0x3CC7, 0x03},
	{0x3CC8, 0xFF},
	{0x3CC9, 0x03},
	{0x3E00, 0x1E},
	{0x3E02, 0x04},
	{0x3E03, 0x00},
	{0x3E20, 0x04},
	{0x3E21, 0x00},
	{0x3E22, 0x1E},
	{0x3E24, 0xBA},
	{0x3E72, 0x85},
	{0x3E76, 0x0C},
	{0x3E77, 0x01},
	{0x3E7A, 0x85},
	{0x3E7E, 0x1F},
	{0x3E82, 0xA6},
	{0x3E86, 0x2D},
	{0x3EE2, 0x33},
	{0x3EE3, 0x03},
	{0x4490, 0x07},
	{0x4494, 0x19},
	{0x4495, 0x00},
	{0x4496, 0xBB},
	{0x4497, 0x00},
	{0x4498, 0x55},
	{0x449A, 0x50},
	{0x449C, 0x50},
	{0x449E, 0x50},
	{0x44A0, 0x3C},
	{0x44A2, 0x19},
	{0x44A4, 0x19},
	{0x44A6, 0x19},
	{0x44A8, 0x4B},
	{0x44AA, 0x4B},
	{0x44AC, 0x4B},
	{0x44AE, 0x4B},
	{0x44B0, 0x3C},
	{0x44B2, 0x19},
	{0x44B4, 0x19},
	{0x44B6, 0x19},
	{0x44B8, 0x4B},
	{0x44BA, 0x4B},
	{0x44BC, 0x4B},
	{0x44BE, 0x4B},
	{0x44C0, 0x3C},
	{0x44C2, 0x19},
	{0x44C4, 0x19},
	{0x44C6, 0x19},
	{0x44C8, 0xF0},
	{0x44CA, 0xEB},
	{0x44CC, 0xEB},
	{0x44CE, 0xE6},
	{0x44D0, 0xE6},
	{0x44D2, 0xBB},
	{0x44D4, 0xBB},
	{0x44D6, 0xBB},
	{0x44D8, 0xE6},
	{0x44DA, 0xE6},
	{0x44DC, 0xE6},
	{0x44DE, 0xE6},
	{0x44E0, 0xE6},
	{0x44E2, 0xBB},
	{0x44E4, 0xBB},
	{0x44E6, 0xBB},
	{0x44E8, 0xE6},
	{0x44EA, 0xE6},
	{0x44EC, 0xE6},
	{0x44EE, 0xE6},
	{0x44F0, 0xE6},
	{0x44F2, 0xBB},
	{0x44F4, 0xBB},
	{0x44F6, 0xBB},
	{0x4538, 0x15},
	{0x4539, 0x15},
	{0x453A, 0x15},
	{0x4544, 0x15},
	{0x4545, 0x15},
	{0x4546, 0x15},
	{0x4550, 0x10},
	{0x4551, 0x10},
	{0x4552, 0x10},
	{0x4553, 0x10},
	{0x4554, 0x10},
	{0x4555, 0x10},
	{0x4556, 0x10},
	{0x4557, 0x10},
	{0x4558, 0x10},
	{0x455C, 0x10},
	{0x455D, 0x10},
	{0x455E, 0x10},
	{0x455F, 0x10},
	{0x4560, 0x10},
	{0x4561, 0x10},
	{0x4562, 0x10},
	{0x4563, 0x10},
	{0x4564, 0x10},
	//HDR
	{0x301A, 0X01},	
	{0x301C, 0X01},
	{0x3050, 0x0E},
	{0x3051, 0X11},
	{0x3054, 0x05},
	{0x3060, 0X15},	
	{0x3070, imx675_GAIN_DEFAULT & 0xFF},
	{0x3071, (imx675_GAIN_DEFAULT>>8) & 0xFF},
	
};

/* Mode configs. Keep separate lists for when HDR is enabled or not. */
static const struct imx675_mode supported_modes_10bit_no_hdr[] = {
	{
		/* Full resolution. */
		.width = 2608,
		.height = 1964,
		.line_length_pix = 2052, //2608, no horizontal blanking
		.crop = {
			.left = imx675_PIXEL_ARRAY_LEFT,
			.top = imx675_PIXEL_ARRAY_TOP,
			.width = 2592,
			.height = 1944,
		},
		.vblank_min = 0,
		.vblank_default = 20,
		.reg_list = {
			.num_of_regs = ARRAY_SIZE(mode_2592x1944_regs),
			.regs = mode_2592x1944_regs,
		},
		.pixel_rate = 280000000,//2376M * 2lane / raw 10    /* 2052*2052*60=252642240 can not run the right fps*/ use 280000000 can run right
		.exposure_lines_min = 4, // 4 <= shr0 <= VMAX - 1
		.exposure_lines_step = 1,
		.hdr = false,
		.remosaic = true
	},
};

static const struct imx675_mode supported_modes_10bit_hdr[] = {
	{
		/* There's only one HDR mode, which is 2x2 downscaled */
		.width = 2608,
		.height = 1964,
		.line_length_pix = 2052,
		.crop = {
			.left = imx675_PIXEL_ARRAY_LEFT,
			.top = imx675_PIXEL_ARRAY_TOP,
			.width = 2592,
			.height = 1944,
		},
		.vblank_min = 0,
		.vblank_default = 20,
		.reg_list = {
			.num_of_regs = ARRAY_SIZE(mode_hdr_regs),
			.regs = mode_hdr_regs,
		},
		.pixel_rate = 280000000,
		.exposure_lines_min = 8 * imx675_HDR_EXPOSURE_RATIO * imx675_HDR_EXPOSURE_RATIO,
		.exposure_lines_step = 2 * imx675_HDR_EXPOSURE_RATIO * imx675_HDR_EXPOSURE_RATIO,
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
	MEDIA_BUS_FMT_SBGGR10_1X10,
	MEDIA_BUS_FMT_SGBRG10_1X10,
	MEDIA_BUS_FMT_SGRBG10_1X10,
	MEDIA_BUS_FMT_SRGGB10_1X10,
};

static const char * const imx675_test_pattern_menu[] = {
	"Disabled",
	"Color Bars",
	"Solid Color",
	"Grey Color Bars",
	"PN9"
};

static const int imx675_test_pattern_val[] = {
	imx675_TEST_PATTERN_DISABLE,
	imx675_TEST_PATTERN_COLOR_BARS,
	imx675_TEST_PATTERN_SOLID_COLOR,
	imx675_TEST_PATTERN_GREY_COLOR,
	imx675_TEST_PATTERN_PN9,
};

/* regulator supplies */
static const char * const imx675_supply_name[] = {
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
#define imx675_XCLR_MIN_DELAY_US	25000
#define imx675_XCLR_DELAY_RANGE_US	10000

struct imx675 {
	struct v4l2_subdev sd;
	struct media_pad pad[NUM_PADS];

	struct v4l2_mbus_framefmt fmt;

	struct clk *inclk;
	u32 inclk_freq;

	struct gpio_desc *reset_gpio;
	struct regulator_bulk_data supplies[ARRAY_SIZE(imx675_supply_name)];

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
	const struct imx675_mode *mode;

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

static inline struct imx675 *to_imx675(struct v4l2_subdev *_sd)
{
	return container_of(_sd, struct imx675, sd);
}

static inline void get_mode_table(unsigned int code,
				  const struct imx675_mode **mode_list,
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
			printk("HDR!!");
			*mode_list = supported_modes_10bit_hdr;
			*num_modes = ARRAY_SIZE(supported_modes_10bit_hdr);
		} else {
			printk("Normal!!");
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
static int imx675_read_reg(struct imx675 *imx675, u16 reg, u32 len, u32 *val)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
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
static int imx675_write_reg(struct imx675 *imx675, u16 reg, u32 len, u32 val)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	u8 buf[6];

	if (len > 4)
		return -EINVAL;
	printk("imx675 addr %04X data %d", reg, val);
	put_unaligned_be16(reg, buf);
	put_unaligned_be32(val << (8 * (4 - len)), buf + 2);
	if (i2c_master_send(client, buf, len + 2) != len + 2)
		return -EIO;

	return 0;
}

/* Write a list of registers */
static int imx675_write_regs(struct imx675 *imx675,
			     const struct imx675_reg *regs, u32 len)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	unsigned int i;
	for (i = 0; i < len; i++) {
		int ret;
		ret = imx675_write_reg(imx675, regs[i].address, 1, regs[i].val);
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
static u32 imx675_get_format_code(struct imx675 *imx675)
{
	unsigned int i;

	lockdep_assert_held(&imx675->mutex);

	i = (imx675->vflip->val ? 2 : 0) |
	    (imx675->hflip->val ? 1 : 0);
	    printk("%d imx675 vflip %d hflip %d",i , imx675->vflip->val, imx675->hflip->val);

	return codes[i];
}

static void imx675_set_default_format(struct imx675 *imx675)
{
	struct v4l2_mbus_framefmt *fmt = &imx675->fmt;

	/* Set default mode to max resolution */
	imx675->mode = &supported_modes_10bit_no_hdr[0];

	/* fmt->code not set as it will always be computed based on flips */
	fmt->colorspace = V4L2_COLORSPACE_RAW;
	fmt->ycbcr_enc = V4L2_MAP_YCBCR_ENC_DEFAULT(fmt->colorspace);
	fmt->quantization = V4L2_MAP_QUANTIZATION_DEFAULT(true,
							  fmt->colorspace,
							  fmt->ycbcr_enc);
	fmt->xfer_func = V4L2_MAP_XFER_FUNC_DEFAULT(fmt->colorspace);
	fmt->width = imx675->mode->width;
	fmt->height = imx675->mode->height;
	fmt->field = V4L2_FIELD_NONE;
}

static int imx675_open(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	struct imx675 *imx675 = to_imx675(sd);
	struct v4l2_mbus_framefmt *try_fmt_img =
		v4l2_subdev_state_get_format(fh->state, IMAGE_PAD);
	struct v4l2_mbus_framefmt *try_fmt_meta =
		v4l2_subdev_state_get_format(fh->state, METADATA_PAD);
	struct v4l2_rect *try_crop;
	printk("imx675 open");
	mutex_lock(&imx675->mutex);

	/* Initialize try_fmt for the image pad */
	if (imx675->hdr_mode->val) {
		try_fmt_img->width = supported_modes_10bit_hdr[0].width;
		try_fmt_img->height = supported_modes_10bit_hdr[0].height;
	} else {
		try_fmt_img->width = supported_modes_10bit_no_hdr[0].width;
		try_fmt_img->height = supported_modes_10bit_no_hdr[0].height;
	}
	try_fmt_img->code = imx675_get_format_code(imx675);
	try_fmt_img->field = V4L2_FIELD_NONE;

	/* Initialize try_fmt for the embedded metadata pad */
	try_fmt_meta->width = imx675_EMBEDDED_LINE_WIDTH;
	try_fmt_meta->height = imx675_NUM_EMBEDDED_LINES;
	try_fmt_meta->code = MEDIA_BUS_FMT_SENSOR_DATA;
	try_fmt_meta->field = V4L2_FIELD_NONE;

	/* Initialize try_crop */
	try_crop = v4l2_subdev_state_get_crop(fh->state, IMAGE_PAD);
	try_crop->left = imx675_PIXEL_ARRAY_LEFT;
	try_crop->top = imx675_PIXEL_ARRAY_TOP;
	try_crop->width = imx675_PIXEL_ARRAY_WIDTH;
	try_crop->height = imx675_PIXEL_ARRAY_HEIGHT;

	mutex_unlock(&imx675->mutex);

	return 0;
}

static int imx675_set_exposure(struct imx675 *imx675, unsigned int val)
{
	
	val = max(val, imx675->mode->exposure_lines_min);
	val -= val % imx675->mode->exposure_lines_step;
	u32 shr;
	shr = imx675->mode->height + imx675->vblank->val - val;
	printk("imx675 exposure %d, SHR = %u \n", val,shr);
	
	imx675_write_reg(imx675, imx675_REG_EXPOSURE_L,
				imx675_REG_VALUE_08BIT,
				shr&0xFF);
	imx675_write_reg(imx675, imx675_REG_EXPOSURE_M,
				imx675_REG_VALUE_08BIT,
				(shr>>8)&0xFF);
	imx675_write_reg(imx675, imx675_REG_EXPOSURE_H,
				imx675_REG_VALUE_08BIT,
				(shr>>16)&0x0F);
	/*
	 * In HDR mode this will set the longest exposure. The sensor
	 * will automatically divide the medium and short ones by 4,16.
	 */
	return 0;
}

static void imx675_adjust_exposure_range(struct imx675 *imx675,
					 struct v4l2_ctrl *ctrl)
{
	int exposure_max, exposure_def;

	/* Honour the VBLANK limits when setting exposure. */
	exposure_max = imx675->mode->height + imx675->vblank->val -
		imx675_EXPOSURE_OFFSET;

	exposure_def = min(exposure_max, imx675->exposure->val);
	printk("imx675 exposure range %d, %d", exposure_def, exposure_max);
	__v4l2_ctrl_modify_range(imx675->exposure, imx675->exposure->minimum,
				 exposure_max, imx675->exposure->step,
				 exposure_def);
}

static int imx675_set_analogue_gain(struct imx675 *imx675, unsigned int val)
{
	int ret;
	printk("imx675 gain %d", val);
	/*
	 * In HDR mode this will set the gain for the longest exposure,
	 * and by default the sensor uses the same gain for all of them.
	 */
	ret = imx675_write_reg(imx675, imx675_REG_GAIN_0_L,
			       imx675_REG_VALUE_08BIT, val&0xFF);
	
	ret = imx675_write_reg(imx675, imx675_REG_GAIN_0_H,
			       imx675_REG_VALUE_08BIT, (val>>8)&0xFF);

	return ret;
}

static int imx675_set_frame_length(struct imx675 *imx675, unsigned int val)
{
	int ret;

	imx675->long_exp_shift = 0;

	while (val > imx675_FRAME_LENGTH_MAX) {
		imx675->long_exp_shift++;
		val >>= 1;
	}
	printk("imx675 framelength %d",val);
	ret = imx675_write_reg(imx675, imx675_REG_FRAME_LENGTH,
			       imx675_REG_VALUE_08BIT, val&0xFF);
	if (ret)
		return ret;

	ret = imx675_write_reg(imx675, imx675_REG_FRAME_LENGTH+1,
			       imx675_REG_VALUE_08BIT, (val>>8)&0xFF);
	if (ret)
		return ret;

	ret = imx675_write_reg(imx675, imx675_REG_FRAME_LENGTH+2,
			       imx675_REG_VALUE_08BIT, (val>>16)&0x0F);

	/*return imx675_write_reg(imx675, imx675_LONG_EXP_SHIFT_REG,
				imx675_REG_VALUE_08BIT, imx675->long_exp_shift);*/
	return ret;
}

static void imx675_set_framing_limits(struct imx675 *imx675)
{
	const struct imx675_mode *mode = imx675->mode;
	unsigned int hblank;

	__v4l2_ctrl_modify_range(imx675->pixel_rate,
				 mode->pixel_rate, mode->pixel_rate,
				 1, mode->pixel_rate);

	/* Update limits and set FPS to default */
	__v4l2_ctrl_modify_range(imx675->vblank, mode->vblank_min,
				 ((1 << imx675_LONG_EXP_SHIFT_MAX) *
					imx675_FRAME_LENGTH_MAX) - mode->height,
				 1, mode->vblank_default);

	/*
	 * Currently PPL is fixed to the mode specified value, so hblank
	 * depends on mode->width only, and is not changeable in any
	 * way other than changing the mode.
	 */
	hblank = mode->line_length_pix - mode->width;
	__v4l2_ctrl_modify_range(imx675->hblank, hblank, hblank, 1, hblank);
}

static int imx675_set_ctrl(struct v4l2_ctrl *ctrl)
{
	struct imx675 *imx675 =
		container_of(ctrl->handler, struct imx675, ctrl_handler);
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	const struct imx675_mode *mode_list;
	unsigned int code, num_modes;
	int ret = 0;

	if (ctrl->id == V4L2_CID_VBLANK) {
		printk("V4L2_CID_VBLANK\n\r");
		imx675_adjust_exposure_range(imx675, ctrl);
	}

	switch (ctrl->id) {
	case V4L2_CID_VBLANK:
		/*
		 * The VBLANK control may change the limits of usable exposure,
		 * so check and adjust if necessary.
		 */
		imx675_adjust_exposure_range(imx675, ctrl);
		break;

	case V4L2_CID_WIDE_DYNAMIC_RANGE:
		/*
		 * The WIDE_DYNAMIC_RANGE control can also be applied immediately
		 * as it doesn't set any registers. Don't do anything if the mode
		 * already matches.
		 */
		 
		printk("SET V4L2_CID_WIDE_DYNAMIC_RANGE CTRL ctrl->val=%d\n\r",ctrl->val);
		
		if (imx675->mode && imx675->mode->hdr != ctrl->val) {
			printk("test\n\r");
			code = imx675_get_format_code(imx675);
			get_mode_table(code, &mode_list, &num_modes, ctrl->val);
			imx675->mode = v4l2_find_nearest_size(mode_list,
							      num_modes,
							      width, height,
							      imx675->mode->width,
							      imx675->mode->height);
			imx675_set_framing_limits(imx675);
		}
		
		printk("SET CTRL imx675->hdr_mode->val=%d\n\r",imx675->hdr_mode->val);
		break;
	}
	/*
	 * Applying V4L2 control value only happens
	 * when power is up for streaming
	 */
	if (pm_runtime_get_if_in_use(&client->dev) == 0)
		return 0;
	printk("imx675 now id: %x", ctrl->id);
	printk("imx675 V4L2_CID_DIGITAL_GAIN %x",V4L2_CID_DIGITAL_GAIN);
	printk("imx675 V4L2_CID_ANALOGUE_GAIN %x",V4L2_CID_ANALOGUE_GAIN);
	printk("imx675 V4L2_CID_EXPOSURE %x",V4L2_CID_EXPOSURE);
	printk("imx675 V4L2_CID_HFLIP %x",V4L2_CID_HFLIP);
	printk("imx675 V4L2_CID_VFLIP %x",V4L2_CID_VFLIP);
	printk("imx675 V4L2_CID_VBLANK %x",V4L2_CID_VBLANK);
	printk("imx675 V4L2_CID_HBLANK %x",V4L2_CID_HBLANK);
	printk("imx675 V4L2_CID_HBLANK %x",V4L2_CID_HBLANK);
	switch (ctrl->id) {
	case V4L2_CID_ANALOGUE_GAIN:
		imx675_set_analogue_gain(imx675, ctrl->val);
		break;
	case V4L2_CID_EXPOSURE:
		ret = imx675_set_exposure(imx675, ctrl->val);
		break;
	case V4L2_CID_DIGITAL_GAIN:
	case V4L2_CID_TEST_PATTERN:
	case V4L2_CID_TEST_PATTERN_RED:
	case V4L2_CID_TEST_PATTERN_GREENR:
	case V4L2_CID_TEST_PATTERN_BLUE:
	case V4L2_CID_TEST_PATTERN_GREENB:
	case V4L2_CID_CAMERA_ORIENTATION:
		printk("imx675 invalid case %x",ctrl->id);
		break;
	case V4L2_CID_HFLIP:
		printk("imx675 HFLIP %d",imx675->hflip->val);
		ret = imx675_write_reg(imx675, imx675_REG_HREVERSE, 1,
				       imx675->hflip->val);
		break;
	case V4L2_CID_VFLIP:
		printk("imx675 VFLIP %d",imx675->vflip->val);
		ret = imx675_write_reg(imx675, imx675_REG_VREVERSE, 1,
				       imx675->vflip->val);
		break;
	case V4L2_CID_VBLANK:
		ret = imx675_set_frame_length(imx675,
					      imx675->mode->height + ctrl->val);
		break;
	/*case V4L2_CID_NOTIFY_GAINS:
		ret = imx675_write_reg(imx675, imx675_REG_COLOUR_BALANCE_BLUE,
				       imx675_REG_VALUE_16BIT,
				       ctrl->p_new.p_u32[0]);
		if (ret)
			break;
		ret = imx675_write_reg(imx675, imx675_REG_COLOUR_BALANCE_RED,
				       imx675_REG_VALUE_16BIT,
				       ctrl->p_new.p_u32[3]);
		break;*/
	case V4L2_CID_WIDE_DYNAMIC_RANGE:
		/* Already handled above. */
		printk("imx675 V4L2_CID_WIDE_DYNAMIC_RANGE %d",imx675->hdr_mode->val);
		break;	
	default:
		dev_info(&client->dev,
			 "ctrl(id:0x%x,val:0x%x) is not handled\n",
			 ctrl->id, ctrl->val);
		ret = -EINVAL;
		break;
	}

	pm_runtime_put(&client->dev);

	return ret;
}

static const struct v4l2_ctrl_ops imx675_ctrl_ops = {
	.s_ctrl = imx675_set_ctrl,
};

static int imx675_enum_mbus_code(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_mbus_code_enum *code)
{
	struct imx675 *imx675 = to_imx675(sd);

	if (code->pad >= NUM_PADS)
		return -EINVAL;
	printk("imx675 enum frame size");
	if (code->pad == IMAGE_PAD) {
		if (code->index >= (ARRAY_SIZE(codes) / 4))
			return -EINVAL;

		mutex_lock(&imx675->mutex);
		code->code = imx675_get_format_code(imx675);
		printk("code %d", code->code);
		mutex_unlock(&imx675->mutex);
	} else {
		if (code->index > 0)
			return -EINVAL;

		code->code = MEDIA_BUS_FMT_SENSOR_DATA;
	}

	return 0;
}

static int imx675_enum_frame_size(struct v4l2_subdev *sd,
				  struct v4l2_subdev_state *sd_state,
				  struct v4l2_subdev_frame_size_enum *fse)
{
	struct imx675 *imx675 = to_imx675(sd);
	u32 code;
	
	if (fse->pad >= NUM_PADS)
		return -EINVAL;
	printk("imx675 enum frame size");
	if (fse->pad == IMAGE_PAD) {
		
		printk("imx675->hdr_mode->val=%d\n\r",imx675->hdr_mode->val);
		const struct imx675_mode *mode_list;
		unsigned int num_modes;
		
		get_mode_table(fse->code, &mode_list, &num_modes,
			       imx675->hdr_mode->val);
		printk("fsc->code %d, nnm_modes %d, hdr %d", fse->code, num_modes, imx675->hdr_mode->val);
		if (fse->index >= num_modes)
			return -EINVAL;

		mutex_lock(&imx675->mutex);
		code = imx675_get_format_code(imx675);
		mutex_unlock(&imx675->mutex);
		printk("fsc->code %d code %d", fse->code, code);
		if (fse->code != code)
			return -EINVAL;

		fse->min_width = mode_list[fse->index].width;
		fse->max_width = fse->min_width;
		fse->min_height = mode_list[fse->index].height;
		fse->max_height = fse->min_height;
	} else {
		printk("Normal Mode!!\r\n");
		if (fse->code != MEDIA_BUS_FMT_SENSOR_DATA || fse->index > 0)
			return -EINVAL;

		fse->min_width = imx675_EMBEDDED_LINE_WIDTH;
		fse->max_width = fse->min_width;
		fse->min_height = imx675_NUM_EMBEDDED_LINES;
		fse->max_height = fse->min_height;
	}

	return 0;
}

static void imx675_reset_colorspace(struct v4l2_mbus_framefmt *fmt)
{
	fmt->colorspace = V4L2_COLORSPACE_RAW;
	fmt->ycbcr_enc = V4L2_MAP_YCBCR_ENC_DEFAULT(fmt->colorspace);
	fmt->quantization = V4L2_MAP_QUANTIZATION_DEFAULT(true,
							  fmt->colorspace,
							  fmt->ycbcr_enc);
	fmt->xfer_func = V4L2_MAP_XFER_FUNC_DEFAULT(fmt->colorspace);
}

static void imx675_update_image_pad_format(struct imx675 *imx675,
					   const struct imx675_mode *mode,
					   struct v4l2_subdev_format *fmt)
{
	fmt->format.width = mode->width;
	fmt->format.height = mode->height;
	fmt->format.field = V4L2_FIELD_NONE;
	imx675_reset_colorspace(&fmt->format);
}

static void imx675_update_metadata_pad_format(struct v4l2_subdev_format *fmt)
{
	fmt->format.width = imx675_EMBEDDED_LINE_WIDTH;
	fmt->format.height = imx675_NUM_EMBEDDED_LINES;
	fmt->format.code = MEDIA_BUS_FMT_SENSOR_DATA;
	fmt->format.field = V4L2_FIELD_NONE;
}

static int imx675_get_pad_format(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_format *fmt)
{
	struct imx675 *imx675 = to_imx675(sd);

	if (fmt->pad >= NUM_PADS)
		return -EINVAL;

	mutex_lock(&imx675->mutex);

	if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
		struct v4l2_mbus_framefmt *try_fmt =
			v4l2_subdev_state_get_format(sd_state,
						   fmt->pad);
		/* update the code which could change due to vflip or hflip */
		try_fmt->code = fmt->pad == IMAGE_PAD ?
				imx675_get_format_code(imx675) :
				MEDIA_BUS_FMT_SENSOR_DATA;
		fmt->format = *try_fmt;
	} else {
		if (fmt->pad == IMAGE_PAD) {
			imx675_update_image_pad_format(imx675, imx675->mode,
						       fmt);
			fmt->format.code = imx675_get_format_code(imx675);
		} else {
			imx675_update_metadata_pad_format(fmt);
		}
	}

	mutex_unlock(&imx675->mutex);
	return 0;
}

static int imx675_set_pad_format(struct v4l2_subdev *sd,
				 struct v4l2_subdev_state *sd_state,
				 struct v4l2_subdev_format *fmt)
{
	struct v4l2_mbus_framefmt *framefmt;
	const struct imx675_mode *mode;
	struct imx675 *imx675 = to_imx675(sd);

	if (fmt->pad >= NUM_PADS)
		return -EINVAL;

	mutex_lock(&imx675->mutex);

	if (fmt->pad == IMAGE_PAD) {
		const struct imx675_mode *mode_list;
		unsigned int num_modes;

		/* Bayer order varies with flips */
		fmt->format.code = imx675_get_format_code(imx675);

		get_mode_table(fmt->format.code, &mode_list, &num_modes,
			       imx675->hdr_mode->val);

		mode = v4l2_find_nearest_size(mode_list,
					      num_modes,
					      width, height,
					      fmt->format.width,
					      fmt->format.height);
		imx675_update_image_pad_format(imx675, mode, fmt);
		if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
			framefmt = v4l2_subdev_state_get_format(sd_state,
							      fmt->pad);
			*framefmt = fmt->format;
		} else {
			imx675->mode = mode;
			imx675_set_framing_limits(imx675);
		}
	} else {
		if (fmt->which == V4L2_SUBDEV_FORMAT_TRY) {
			framefmt = v4l2_subdev_state_get_format(sd_state,
							      fmt->pad);
			*framefmt = fmt->format;
		} else {
			/* Only one embedded data mode is supported */
			imx675_update_metadata_pad_format(fmt);
		}
	}

	mutex_unlock(&imx675->mutex);

	return 0;
}

static const struct v4l2_rect *
__imx675_get_pad_crop(struct imx675 *imx675, struct v4l2_subdev_state *sd_state,
		      unsigned int pad, enum v4l2_subdev_format_whence which)
{
	switch (which) {
	case V4L2_SUBDEV_FORMAT_TRY:
		printk("imx675 pad crop try");
		return v4l2_subdev_state_get_crop(sd_state, pad);
	case V4L2_SUBDEV_FORMAT_ACTIVE:
		printk("imx675 pad crop active");
		return &imx675->mode->crop;
	}

	return NULL;
}

static int imx675_get_selection(struct v4l2_subdev *sd,
				struct v4l2_subdev_state *sd_state,
				struct v4l2_subdev_selection *sel)
{
	switch (sel->target) {
	case V4L2_SEL_TGT_CROP: {
		struct imx675 *imx675 = to_imx675(sd);
	printk("imx675 get select");
		mutex_lock(&imx675->mutex);
		sel->r = *__imx675_get_pad_crop(imx675, sd_state, sel->pad,
						sel->which);
		mutex_unlock(&imx675->mutex);

		return 0;
	}

	case V4L2_SEL_TGT_NATIVE_SIZE:
		sel->r.left = 0;
		sel->r.top = 0;
		sel->r.width = imx675_NATIVE_WIDTH;
		sel->r.height = imx675_NATIVE_HEIGHT;
		printk("imx675 native size");
		return 0;

	case V4L2_SEL_TGT_CROP_DEFAULT:
	case V4L2_SEL_TGT_CROP_BOUNDS:
		sel->r.left = imx675_PIXEL_ARRAY_LEFT;
		sel->r.top = imx675_PIXEL_ARRAY_TOP;
		sel->r.width = imx675_PIXEL_ARRAY_WIDTH;
		sel->r.height = imx675_PIXEL_ARRAY_HEIGHT;
		printk("imx675 crop");
		return 0;
	}

	return -EINVAL;
}

/* Start streaming */
static int imx675_start_streaming(struct imx675 *imx675)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	const struct imx675_reg_list *reg_list, *freq_regs;
	int i, ret;
	u32 val;
	printk("imx675 start stream");
	if (!imx675->common_regs_written) {
		printk("imx675 set common reg");
		ret = imx675_write_regs(imx675, mode_common_regs,
					ARRAY_SIZE(mode_common_regs));
		if (ret) {
			dev_err(&client->dev, "%s failed to set common settings\n",
				__func__);
			return ret;
		}

		/*ret = imx675_read_reg(imx675, imx675_REG_BASE_SPC_GAINS_L,
				      imx675_REG_VALUE_08BIT, &val);
		if (ret == 0 && val == 0x40) {
			for (i = 0; i < 54 && ret == 0; i++) {
				ret = imx675_write_reg(imx675,
						       imx675_REG_BASE_SPC_GAINS_L + i,
						       imx675_REG_VALUE_08BIT,
						       pdaf_gains[0][i % 9]);
			}
			for (i = 0; i < 54 && ret == 0; i++) {
				ret = imx675_write_reg(imx675,
						       imx675_REG_BASE_SPC_GAINS_R + i,
						       imx675_REG_VALUE_08BIT,
						       pdaf_gains[1][i % 9]);
			}
		}
		if (ret) {
			dev_err(&client->dev, "%s failed to set PDAF gains\n",
				__func__);
			return ret;
		}*/

		imx675->common_regs_written = true;
	}

	/* Apply default values of current mode */
	reg_list = &imx675->mode->reg_list;
	printk("imx675 set mode");
	ret = imx675_write_regs(imx675, reg_list->regs, reg_list->num_of_regs);
	if (ret) {
		dev_err(&client->dev, "%s failed to set mode\n", __func__);
		return ret;
	}

	/* Update the link frequency registers */
	/*freq_regs = &link_freq_regs[imx675->link_freq_idx];
	ret = imx675_write_regs(imx675, freq_regs->regs,
				freq_regs->num_of_regs);
	if (ret) {
		dev_err(&client->dev, "%s failed to set link frequency registers\n",
			__func__);
		return ret;
	}
	printk("imx675 set link freq finished");*/
	/* Quad Bayer re-mosaic adjustments (for full-resolution mode only) */
	/*if (imx675->mode->remosaic && qbc_adjust > 0) {
		imx675_write_reg(imx675, imx675_LPF_INTENSITY,
				 imx675_REG_VALUE_08BIT, qbc_adjust);
		imx675_write_reg(imx675,
				 imx675_LPF_INTENSITY_EN,
				 imx675_REG_VALUE_08BIT,
				 imx675_LPF_INTENSITY_ENABLED);
	} else {
		imx675_write_reg(imx675,
				 imx675_LPF_INTENSITY_EN,
				 imx675_REG_VALUE_08BIT,
				 imx675_LPF_INTENSITY_DISABLED);
	}*/
	/* Apply customized values from user */
	ret =  __v4l2_ctrl_handler_setup(imx675->sd.ctrl_handler);
	if (ret)
		return ret;
	printk("imx675 v4l2 ctl handler setup finished");
	/* set stream on register */
	imx675_write_reg(imx675, imx675_REG_MODE_SELECT, imx675_REG_VALUE_08BIT, imx675_MODE_STREAMING);
	printk("imx675 set streaming start");
	/*delay*/
	msleep(30);
	//usleep_range(imx675_XCLR_MIN_DELAY_US, imx675_XCLR_MIN_DELAY_US + imx675_XCLR_DELAY_RANGE_US);
	/* set Master mode on register */
	imx675_write_reg(imx675, 0x3002, imx675_REG_VALUE_08BIT, 0x00);
	return 0;
}

/* Stop streaming */
static void imx675_stop_streaming(struct imx675 *imx675)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	int ret;
	printk("imx675 stop stream");
	/* set stream off register */
	ret = imx675_write_reg(imx675, imx675_REG_MODE_SELECT,
			       imx675_REG_VALUE_08BIT, imx675_MODE_STANDBY);
	if (ret)
		dev_err(&client->dev, "%s failed to set stream\n", __func__);
}

static int imx675_set_stream(struct v4l2_subdev *sd, int enable)
{
	struct imx675 *imx675 = to_imx675(sd);
	struct i2c_client *client = v4l2_get_subdevdata(sd);
	int ret = 0;
	printk("imx675 set stream");
	mutex_lock(&imx675->mutex);
	if (imx675->streaming == enable) {
		mutex_unlock(&imx675->mutex);
		return 0;
	}

	if (enable) {
		ret = pm_runtime_get_sync(&client->dev);
		if (ret < 0) {
			pm_runtime_put_noidle(&client->dev);
			goto err_unlock;
		}

		/*
		 * Apply default & customized values
		 * and then start streaming.
		 */
		ret = imx675_start_streaming(imx675);
		if (ret)
			goto err_rpm_put;
	} else {
		imx675_stop_streaming(imx675);
		pm_runtime_put(&client->dev);
	}

	imx675->streaming = enable;

	/* vflip/hflip and hdr mode cannot change during streaming */
	__v4l2_ctrl_grab(imx675->vflip, enable);
	__v4l2_ctrl_grab(imx675->hflip, enable);
	__v4l2_ctrl_grab(imx675->hdr_mode, enable);

	mutex_unlock(&imx675->mutex);

	return ret;

err_rpm_put:
	pm_runtime_put(&client->dev);
err_unlock:
	mutex_unlock(&imx675->mutex);

	return ret;
}

/* Power/clock management functions */
static int imx675_power_on(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct imx675 *imx675 = to_imx675(sd);
	int ret;
	printk("imx675 power on");
	ret = regulator_bulk_enable(ARRAY_SIZE(imx675_supply_name),
				    imx675->supplies);
	if (ret) {
		dev_err(&client->dev, "%s: failed to enable regulators\n",
			__func__);
		return ret;
	}

	ret = clk_prepare_enable(imx675->inclk);
	if (ret) {
		dev_err(&client->dev, "%s: failed to enable clock\n",
			__func__);
		goto reg_off;
	}

	gpiod_set_value_cansleep(imx675->reset_gpio, 1);
	usleep_range(imx675_XCLR_MIN_DELAY_US,
		     imx675_XCLR_MIN_DELAY_US + imx675_XCLR_DELAY_RANGE_US);

	return 0;

reg_off:
	regulator_bulk_disable(ARRAY_SIZE(imx675_supply_name),
			       imx675->supplies);
	return ret;
}

static int imx675_power_off(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct imx675 *imx675 = to_imx675(sd);
	printk("imx675 power off");
	gpiod_set_value_cansleep(imx675->reset_gpio, 0);
	regulator_bulk_disable(ARRAY_SIZE(imx675_supply_name),
			       imx675->supplies);
	clk_disable_unprepare(imx675->inclk);

	/* Force reprogramming of the common registers when powered up again. */
	imx675->common_regs_written = false;

	return 0;
}

static int __maybe_unused imx675_suspend(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct imx675 *imx675 = to_imx675(sd);
	printk("imx675 suspend");
	if (imx675->streaming)
		imx675_stop_streaming(imx675);

	return 0;
}

static int __maybe_unused imx675_resume(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct imx675 *imx675 = to_imx675(sd);
	int ret;
	printk("imx675 resume");
	if (imx675->streaming) {
		ret = imx675_start_streaming(imx675);
		if (ret)
			goto error;
	}

	return 0;

error:
	imx675_stop_streaming(imx675);
	imx675->streaming = 0;
	return ret;
}

static int imx675_get_regulators(struct imx675 *imx675)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(imx675_supply_name); i++)
		imx675->supplies[i].supply = imx675_supply_name[i];

	return devm_regulator_bulk_get(&client->dev,
				       ARRAY_SIZE(imx675_supply_name),
				       imx675->supplies);
}

/* Verify chip ID */
static int imx675_identify_module(struct imx675 *imx675)
{
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	int ret;
	u32 val, val1;
	
	ret = imx675_write_reg(imx675, 0x3000,
			      imx675_REG_VALUE_08BIT, 0);

	ret = imx675_read_reg(imx675, imx675_REG_CHIP_ID,
			      imx675_REG_VALUE_08BIT, &val);
	dev_err(&client->dev, "read %08x val %08x\n",imx675_REG_CHIP_ID,val);
	ret = imx675_read_reg(imx675, imx675_REG_CHIP_ID+1,
			      imx675_REG_VALUE_08BIT, &val1);
	dev_err(&client->dev, "read %08x val1 %08x\n",imx675_REG_CHIP_ID+1,val1);
	val = val | (val1<<8);
	if (ret) {
		dev_err(&client->dev, "failed to read chip id %x, with error %d\n",
			imx675_CHIP_ID, ret);
		return ret;
	}

	if (val != imx675_CHIP_ID) {
		dev_err(&client->dev, "chip id mismatch: %x!=%x\n",
			imx675_CHIP_ID, val);
		return -EIO;
	}

	dev_info(&client->dev, "camera module ID 0x%04x\n", val);
	snprintf(imx675->sd.name, sizeof(imx675->sd.name), "imx675");


	return 0;
}

static const struct v4l2_subdev_core_ops imx675_core_ops = {
	.subscribe_event = v4l2_ctrl_subdev_subscribe_event,
	.unsubscribe_event = v4l2_event_subdev_unsubscribe,
};

static const struct v4l2_subdev_video_ops imx675_video_ops = {
	.s_stream = imx675_set_stream,
};

static const struct v4l2_subdev_pad_ops imx675_pad_ops = {
	.enum_mbus_code = imx675_enum_mbus_code,
	.get_fmt = imx675_get_pad_format,
	.set_fmt = imx675_set_pad_format,
	.get_selection = imx675_get_selection,
	.enum_frame_size = imx675_enum_frame_size,
};

static const struct v4l2_subdev_ops imx675_subdev_ops = {
	.core = &imx675_core_ops,
	.video = &imx675_video_ops,
	.pad = &imx675_pad_ops,
};

static const struct v4l2_subdev_internal_ops imx675_internal_ops = {
	.open = imx675_open,
};

static const struct v4l2_ctrl_config imx675_notify_gains_ctrl = {
	.ops = &imx675_ctrl_ops,
	.id = V4L2_CID_NOTIFY_GAINS,
	.type = V4L2_CTRL_TYPE_U32,
	.min = imx675_COLOUR_BALANCE_MIN,
	.max = imx675_COLOUR_BALANCE_MAX,
	.step = imx675_COLOUR_BALANCE_STEP,
	.def = imx675_COLOUR_BALANCE_DEFAULT,
	.dims = { 4 },
	.elem_size = sizeof(u32),
};

/* Initialize control handlers */
static int imx675_init_controls(struct imx675 *imx675)
{
	struct v4l2_ctrl_handler *ctrl_hdlr;
	struct i2c_client *client = v4l2_get_subdevdata(&imx675->sd);
	struct v4l2_fwnode_device_properties props;
	struct v4l2_ctrl *ctrl;
	unsigned int i;
	int ret;

	ctrl_hdlr = &imx675->ctrl_handler;
	ret = v4l2_ctrl_handler_init(ctrl_hdlr, 16);
	if (ret)
		return ret;

	mutex_init(&imx675->mutex);
	ctrl_hdlr->lock = &imx675->mutex;

	/* By default, PIXEL_RATE is read only */
	imx675->pixel_rate = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					       V4L2_CID_PIXEL_RATE,
					       imx675_INITIAL_PIXEL_RATE,
					       imx675_INITIAL_PIXEL_RATE, 1,
					       imx675_INITIAL_PIXEL_RATE);

	ctrl = v4l2_ctrl_new_int_menu(ctrl_hdlr, &imx675_ctrl_ops,
				      V4L2_CID_LINK_FREQ, 0, 0,
				      &link_freqs[imx675->link_freq_idx]);
	if (ctrl)
		ctrl->flags |= V4L2_CTRL_FLAG_READ_ONLY;

	/*
	 * Create the controls here, but mode specific limits are setup
	 * in the imx675_set_framing_limits() call below.
	 */
	imx675->vblank = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					   V4L2_CID_VBLANK, 0, 0xffff, 1, 0);
	imx675->hblank = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					   V4L2_CID_HBLANK, 0, 0xffff, 1, 0);

	imx675->exposure = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					     V4L2_CID_EXPOSURE,
					     imx675_EXPOSURE_MIN,
					     imx675_EXPOSURE_MAX,
					     imx675_EXPOSURE_STEP,
					     imx675_EXPOSURE_DEFAULT);

	v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops, V4L2_CID_ANALOGUE_GAIN,
			  imx675_GAIN_MIN, imx675_GAIN_MAX,
			  imx675_GAIN_STEP, imx675_GAIN_DEFAULT);
	  

	/*v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops, V4L2_CID_DIGITAL_GAIN,
			  imx675_DGTL_GAIN_MIN, imx675_DGTL_GAIN_MAX,
			  imx675_DGTL_GAIN_STEP, imx675_DGTL_GAIN_DEFAULT);*/

	imx675->hflip = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					  V4L2_CID_HFLIP, 0, 1, 1, 0);

	imx675->vflip = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					  V4L2_CID_VFLIP, 0, 1, 1, 0);
	//v4l2_ctrl_cluster(2, &imx675->hflip);

	/*v4l2_ctrl_new_std_menu_items(ctrl_hdlr, &imx675_ctrl_ops,
				     V4L2_CID_TEST_PATTERN,
				     ARRAY_SIZE(imx675_test_pattern_menu) - 1,
				     0, 0, imx675_test_pattern_menu);*/
	//for (i = 0; i < 4; i++) {
		/*
		 * The assumption is that
		 * V4L2_CID_TEST_PATTERN_GREENR == V4L2_CID_TEST_PATTERN_RED + 1
		 * V4L2_CID_TEST_PATTERN_BLUE   == V4L2_CID_TEST_PATTERN_RED + 2
		 * V4L2_CID_TEST_PATTERN_GREENB == V4L2_CID_TEST_PATTERN_RED + 3
		 */
	//	v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
	//			  V4L2_CID_TEST_PATTERN_RED + i,
	//			  imx675_TEST_PATTERN_COLOUR_MIN,
	//			  imx675_TEST_PATTERN_COLOUR_MAX,
	//			  imx675_TEST_PATTERN_COLOUR_STEP,
	//			  imx675_TEST_PATTERN_COLOUR_MAX);
		/* The "Solid color" pattern is white by default */
	//}

	//v4l2_ctrl_new_custom(ctrl_hdlr, &imx675_notify_gains_ctrl, NULL);
	//---------HDR---------//
    imx675->hdr_mode = v4l2_ctrl_new_std(ctrl_hdlr, &imx675_ctrl_ops,
					     V4L2_CID_WIDE_DYNAMIC_RANGE,
					     0, 1, 1, 0);		  				     
	//---------HDR---------//	
	
					      
	ret = v4l2_fwnode_device_parse(&client->dev, &props);
	if (ret)
		goto error;

	v4l2_ctrl_new_fwnode_properties(ctrl_hdlr, &imx675_ctrl_ops, &props);

	if (ctrl_hdlr->error) {
		ret = ctrl_hdlr->error;
		dev_err(&client->dev, "%s control init failed (%d)\n",
			__func__, ret);
		goto error;
	}

	imx675->hblank->flags |= V4L2_CTRL_FLAG_READ_ONLY;
	imx675->hflip->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;
	imx675->vflip->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;
	imx675->hdr_mode->flags |= V4L2_CTRL_FLAG_MODIFY_LAYOUT;

	imx675->sd.ctrl_handler = ctrl_hdlr;

	/* Setup exposure and frame/line length limits. */
	mutex_lock(&imx675->mutex);
	imx675_set_framing_limits(imx675);
	mutex_unlock(&imx675->mutex);

	return 0;

error:
	v4l2_ctrl_handler_free(ctrl_hdlr);
	mutex_destroy(&imx675->mutex);

	return ret;
}

static void imx675_free_controls(struct imx675 *imx675)
{
	v4l2_ctrl_handler_free(imx675->sd.ctrl_handler);
	mutex_destroy(&imx675->mutex);
}

static int imx675_check_hwcfg(struct device *dev, struct imx675 *imx675)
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
	/*if (ep_cfg.bus.mipi_csi2.num_data_lanes != 2) {
		dev_err(dev, "only 2 data lanes are currently supported\n");
		goto error_out;
	}*/

	/* Check the link frequency set in device tree */
	if (!ep_cfg.nr_of_link_frequencies) {
		dev_err(dev, "link-frequency property not found in DT\n");
		goto error_out;
	}

	for (i = 0; i < ARRAY_SIZE(link_freqs); i++) {
		if (link_freqs[i] == ep_cfg.link_frequencies[0]) {
			imx675->link_freq_idx = i;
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

static int imx675_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct imx675 *imx675;
	int ret;
	printk("imx675 probes");
	imx675 = devm_kzalloc(&client->dev, sizeof(*imx675), GFP_KERNEL);
	if (!imx675)
		return -ENOMEM;

	v4l2_i2c_subdev_init(&imx675->sd, client, &imx675_subdev_ops);

	/* Check the hardware configuration in device tree */
	if (imx675_check_hwcfg(dev, imx675))
		return -EINVAL;

	/* Get system clock (inclk) */
	imx675->inclk = devm_clk_get(dev, "inclk");


	if (IS_ERR(imx675->inclk))
		return dev_err_probe(dev, PTR_ERR(imx675->inclk),
				     "failed to get inclk\n");
	else if(imx675->inclk == NULL)
		printk("imx675->inclk is NULL");
	else
		printk("imx675->inclk %p",imx675->inclk );

	imx675->inclk_freq = clk_get_rate(imx675->inclk);
	if (imx675->inclk_freq != imx675_INCLK_FREQ)
		return dev_err_probe(dev, -EINVAL,
				     "inclk frequency not supported: %d Hz\n",
				     imx675->inclk_freq);
	clk_set_rate(imx675->inclk, 27000000);
	ret = clk_prepare_enable(imx675->inclk);
	if (ret) {
		dev_err(&client->dev, "%s: failed to enable clock\n",
			__func__);
	}
	
	ret = imx675_get_regulators(imx675);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get regulators\n");

	/* Request optional enable pin */
	imx675->reset_gpio = devm_gpiod_get_optional(dev, "reset",
						     GPIOD_OUT_HIGH);
	if(imx675->reset_gpio == NULL)
		printk("imx675->reset_gpio is NULL");
	else if(IS_ERR(imx675->reset_gpio))
		printk("imx675->reset_gpio is error");
	else
		printk("imx675->reset_gpio %p",imx675->reset_gpio);
	
	/*
	 * The sensor must be powered for imx675_identify_module()
	 * to be able to read the CHIP_ID register
	 */
	ret = imx675_power_on(dev);
	if (ret)
		return ret;

	/*ret = imx675_identify_module(imx675);
	if (ret)
		goto error_power_off;*/

	/* Initialize default format */
	imx675_set_default_format(imx675);

	/* Enable runtime PM and turn off the device */
	pm_runtime_set_active(dev);
	pm_runtime_enable(dev);
	pm_runtime_idle(dev);

	/* This needs the pm runtime to be registered. */
	ret = imx675_init_controls(imx675);
	if (ret)
		goto error_pm_runtime;

	/* Initialize subdev */
	imx675->sd.internal_ops = &imx675_internal_ops;
	imx675->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE |
			    V4L2_SUBDEV_FL_HAS_EVENTS;
	imx675->sd.entity.function = MEDIA_ENT_F_CAM_SENSOR;

	/* Initialize source pads */
	imx675->pad[IMAGE_PAD].flags = MEDIA_PAD_FL_SOURCE;
	imx675->pad[METADATA_PAD].flags = MEDIA_PAD_FL_SOURCE;

	ret = media_entity_pads_init(&imx675->sd.entity, NUM_PADS, imx675->pad);
	if (ret) {
		dev_err(dev, "failed to init entity pads: %d\n", ret);
		goto error_handler_free;
	}

	ret = v4l2_async_register_subdev_sensor(&imx675->sd);
	if (ret < 0) {
		dev_err(dev, "failed to register sensor sub-device: %d\n", ret);
		goto error_media_entity;
	}
	printk("imx675 probe finished");
	return 0;

error_media_entity:
	media_entity_cleanup(&imx675->sd.entity);

error_handler_free:
	imx675_free_controls(imx675);

error_pm_runtime:
	pm_runtime_disable(&client->dev);
	pm_runtime_set_suspended(&client->dev);

error_power_off:
	imx675_power_off(&client->dev);

	return ret;
}

static void imx675_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct imx675 *imx675 = to_imx675(sd);

	v4l2_async_unregister_subdev(sd);
	media_entity_cleanup(&sd->entity);
	imx675_free_controls(imx675);

	pm_runtime_disable(&client->dev);
	if (!pm_runtime_status_suspended(&client->dev))
		imx675_power_off(&client->dev);
	pm_runtime_set_suspended(&client->dev);
}

static const struct of_device_id imx675_dt_ids[] = {
	{ .compatible = "sony,imx675" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, imx675_dt_ids);

static const struct dev_pm_ops imx675_pm_ops = {
	SET_SYSTEM_SLEEP_PM_OPS(imx675_suspend, imx675_resume)
	SET_RUNTIME_PM_OPS(imx675_power_off, imx675_power_on, NULL)
};

static struct i2c_driver imx675_i2c_driver = {
	.driver = {
		.name = "imx675",
		.of_match_table	= imx675_dt_ids,
		.pm = &imx675_pm_ops,
	},
	.probe = imx675_probe,
	.remove = imx675_remove,
};

module_i2c_driver(imx675_i2c_driver);

MODULE_AUTHOR("David Plowman <david.plowman@raspberrypi.com>");
MODULE_DESCRIPTION("Sony imx675 sensor driver");
MODULE_LICENSE("GPL v2");
