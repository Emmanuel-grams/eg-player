#ifndef CONV_HPP
#define CONV_HPP

// Lyrelight: demucs.cpp's convolutions, with the same templates and results, done by fastops.hpp.

#include "fastops.hpp"
#include "model.hpp"
#include "tensor.hpp"
#include <Eigen/Dense>
#include <iostream>
#include <unsupported/Eigen/CXX11/Tensor>

namespace demucscpp
{

template <int in_channels, int out_channels, int kernel_height,
          int kernel_width, int stride_height, int stride_width, int pad_height,
          int pad_width, int dilation_height, int dilation_width>
Eigen::Tensor3dXf conv2d(const Eigen::Tensor3dXf &x, const Eigen::Tensor4dXf &w,
                         const Eigen::Tensor1dXf &b)
{
    return egfast::conv2d(x, w, b, stride_height, stride_width, pad_height, pad_width, dilation_height,
                          dilation_width, false);
}

template <int in_channels, int out_channels, int kernel_height,
          int kernel_width, int stride_height, int stride_width, int pad_height,
          int pad_width, int dilation_height, int dilation_width>
Eigen::Tensor3dXf conv2d_fused_gelu(const Eigen::Tensor3dXf &x,
                                    const Eigen::Tensor4dXf &w,
                                    const Eigen::Tensor1dXf &b)
{
    return egfast::conv2d(x, w, b, stride_height, stride_width, pad_height, pad_width, dilation_height,
                          dilation_width, true);
}

template <int in_channels, int out_channels, int kernel_size, int stride,
          int pad, int dilation>
Eigen::Tensor3dXf conv1d(const Eigen::Tensor3dXf &x, const Eigen::Tensor3dXf &w,
                         const Eigen::Tensor1dXf &b)
{
    return egfast::conv1d(x, w, b, stride, pad, dilation, false);
}

template <int in_channels, int out_channels, int kernel_size, int stride,
          int pad, int dilation>
Eigen::Tensor3dXf conv1d_fused_gelu(const Eigen::Tensor3dXf &x,
                                    const Eigen::Tensor3dXf &w,
                                    const Eigen::Tensor1dXf &b)
{
    return egfast::conv1d(x, w, b, stride, pad, dilation, true);
}

template <int in_channels, int out_channels, int kernel_height,
          int kernel_width, int stride_height, int stride_width, int pad_height,
          int pad_width, int dilation_height, int dilation_width>
Eigen::Tensor3dXf conv2d_tr(const Eigen::Tensor3dXf &x,
                            const Eigen::Tensor4dXf &w,
                            const Eigen::Tensor1dXf &b)
{
    static_assert(pad_height == 0 && pad_width == 0, "only unpadded transposed convolutions");
    return egfast::conv2d_tr(x, w, b, stride_height, stride_width, dilation_height, dilation_width, false);
}

template <int in_channels, int out_channels, int kernel_height,
          int kernel_width, int stride_height, int stride_width, int pad_height,
          int pad_width, int dilation_height, int dilation_width>
Eigen::Tensor3dXf conv2d_tr_fused_gelu(const Eigen::Tensor3dXf &x,
                                       const Eigen::Tensor4dXf &w,
                                       const Eigen::Tensor1dXf &b)
{
    static_assert(pad_height == 0 && pad_width == 0, "only unpadded transposed convolutions");
    return egfast::conv2d_tr(x, w, b, stride_height, stride_width, dilation_height, dilation_width, true);
}

template <int in_channels, int out_channels, int kernel_size, int stride,
          int pad, int dilation>
Eigen::Tensor3dXf conv1d_tr(const Eigen::Tensor3dXf &x,
                            const Eigen::Tensor3dXf &w,
                            const Eigen::Tensor1dXf &b)
{
    static_assert(pad == 0, "only unpadded transposed convolutions");
    return egfast::conv1d_tr(x, w, b, stride, dilation, false);
}

template <int in_channels, int out_channels, int kernel_size, int stride,
          int pad, int dilation>
Eigen::Tensor3dXf conv1d_tr_fused_gelu(const Eigen::Tensor3dXf &x,
                                       const Eigen::Tensor3dXf &w,
                                       const Eigen::Tensor1dXf &b)
{
    static_assert(pad == 0, "only unpadded transposed convolutions");
    return egfast::conv1d_tr(x, w, b, stride, dilation, true);
}

} // namespace demucscpp

#endif // CONV_HPP
